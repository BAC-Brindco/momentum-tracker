"""Push the three tables whose SOURCE is this workstation, into Supabase.

WHAT THIS IS AND IS NOT
-----------------------
It is NOT a mirror of the pipeline any more. Supabase now holds the real
bronze/silver/gold: the pipeline runs on a GitHub runner (NSE reachability confirmed
VIABLE from two runner pools -- see ops.egress_probe) and the scan reads gold and
writes momentum in that same database. A mirror would be a second copy of data the
cloud already owns, i.e. a second thing that can disagree with itself.

What remains are the three tables whose inputs are FILES ON THIS MACHINE that no
runner can reach:

    momentum.sector_map    <- India_Equities_Screener_Classification.xlsx
    momentum.sector_flow   <- the NSDL FPI share (fortnightly)
    momentum.market_flow   <- the NSDL FPI share

Until those feeds are fetched over HTTP in the cloud, this is how they get there.

ATOMICITY
---------
One transaction: every target truncated and refilled together. A reader sees the whole
previous publish or the whole new one, never a sector map from today beside flows from
last fortnight.

THE AUDIT LOG USES A SEPARATE CONNECTION
----------------------------------------
publish_log is written on its own autocommit connection. Sharing the data transaction
would mean a rollback erased the record of the failure along with the data -- and a
log that only survives success cannot tell you why something is stale.

IF GITHUB EGRESS IS EVER BLOCKED
--------------------------------
Do not rebuild a mirror. Point the pipeline itself at Supabase from here:

    DATABASE_URL=<supabase pooler URI> nse-eod run-daily

Same code, same tables, different host.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from typing import Any

import psycopg
import structlog
from psycopg import sql
from psycopg.rows import dict_row

from app.config import Settings, get_settings
from app.db import connection as source_connection

log = structlog.get_logger(__name__)


class PublishError(RuntimeError):
    """Raised for a condition that should stop the publish before it writes."""


@dataclass(frozen=True)
class Spec:
    """One table to copy. `source` is SQL producing exactly `columns`, in order.

    The column list is written out explicitly and never taken from `SELECT *`. The
    local and cloud schemas are deliberately NOT identical -- local scan_run carries
    started_at/finished_at while the cloud carries published_at, and local sector_map
    carries source/loaded_at that the dashboard never reads -- so positional copying
    would silently shift values into the wrong columns.
    """

    target: str
    columns: tuple[str, ...]
    source: str
    why: str = ""


# =============================================================================
# WHAT GETS PUBLISHED
# =============================================================================
# Only workstation-origin data. The pipeline-mirror specs that used to live here
# (eod_slice, security, index_daily, trading_calendar, corp_action_event, isin_link)
# are gone: their targets were dropped in the transition, and the cloud now fetches
# that data from NSE itself.
#
# Published WHOLE, not scoped. sector_map is one row per security (~2,800) and the
# flow tables are fortnightly aggregates (~1,800 rows between them). There is nothing
# to economise, and a scoped copy would only add a rule that can be wrong.

_SPECS: tuple[Spec, ...] = (
    Spec(
        target="momentum.sector_map",
        columns=("isin", "symbol", "broad_sector", "sector", "broad_industry",
                 "industry", "confidence", "match_score"),
        source="""
            SELECT isin, symbol, broad_sector, sector, broad_industry, industry,
                   confidence, match_score
              FROM momentum.sector_map
        """,
        why="Column ORDER differs from the local table, which puts match_method and "
            "source between industry and confidence. COPY matches by POSITION, so "
            "the list is explicit and never SELECT *.",
    ),
    Spec(
        target="momentum.sector_flow",
        columns=("period_end", "period_start", "period_label", "report_date",
                 "nsdl_sector", "broad_sector", "net_inr_cr", "asset_group"),
        source="""
            SELECT period_end, period_start, period_label, report_date, nsdl_sector,
                   broad_sector, net_inr_cr, asset_group
              FROM momentum.sector_flow
        """,
        why="NSDL publishes fortnightly, so this is unchanged on most days. Cheap "
            "enough to resend rather than maintain a delta rule.",
    ),
    Spec(
        target="momentum.market_flow",
        columns=("trade_date", "investor", "instrument", "net_inr_cr",
                 "gross_buy_inr_cr", "gross_sell_inr_cr"),
        source="""
            SELECT trade_date, investor, instrument, net_inr_cr, gross_buy_inr_cr,
                   gross_sell_inr_cr
              FROM momentum.market_flow
        """,
    ),
)


# =============================================================================
# scope
# =============================================================================
def resolve_scope(settings: Settings | None = None) -> dict[str, Any]:
    """Row counts and a trade date for the audit log.

    Much smaller than it was. The old version resolved a session window, an ISIN set
    and a set of index keys, because the publisher had to decide which slice of the
    panel to mirror. It mirrors no panel now, so there is nothing to scope -- but the
    publish_log row is still worth populating, since "the sector map has not changed
    in three weeks" is a question someone will ask.

    Derived from the database, never the wall clock, so a manual re-run records the
    same trade date as the scheduled one.
    """
    s = settings or get_settings()

    with source_connection(s) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT max(trade_date) AS d FROM momentum.scan_run WHERE status = 'success'"
        )
        row = cur.fetchone()
        trade_date = row["d"] if row else None

        cur.execute("SELECT count(*) AS n FROM momentum.sector_map")
        mapped = cur.fetchone()["n"]
        if mapped == 0:
            raise PublishError(
                "momentum.sector_map is empty, so there is nothing to publish. "
                "Run `momentum load-sectors` first."
            )

        cur.execute("SELECT max(period_end) AS d FROM momentum.sector_flow")
        flow_asof = (cur.fetchone() or {}).get("d")

    return {
        "trade_date": trade_date,
        "source_max_date": flow_asof,   # newest NSDL fortnight, the real freshness
        "isins": [],
        "universe_isins": mapped,
        "sessions": 0,
        "index_keys": [],
    }


# =============================================================================
# the copy
# =============================================================================
def _render(spec: Spec, scope: dict[str, Any]) -> sql.Composed:
    """Inline the scope as SQL literals.

    COPY cannot take bound parameters, so the values have to be part of the statement
    text. psycopg's Literal does the quoting and array rendering, which is what keeps
    this injection-safe -- the ISIN list comes from our own database, but building
    SQL by string concatenation would still be the wrong habit to establish here.
    """
    # No spec currently uses a placeholder -- all three tables publish whole. The
    # machinery is kept rather than deleted because the NSDL feeds will eventually
    # want a date bound, and because sql.SQL().format() with an empty mapping is a
    # no-op rather than a special case.
    placeholders = {
        "isins": sql.Literal(scope.get("isins") or []),
        "index_keys": sql.Literal(scope.get("index_keys") or []),
    }
    needed = {k: v for k, v in placeholders.items() if "{" + k + "}" in spec.source}
    return sql.SQL(spec.source).format(**needed)


_NO_DSN = (
    "PUBLISH_DSN is not set, so there is no cloud database to publish to. "
    "Set it to the Supabase Postgres connection string (Project Settings -> "
    "Database -> Connection string -> URI). Use the POOLER host on port "
    "6543 unless you need session features; the direct host is IPv6-only on "
    "newer projects and will fail to resolve from some networks."
)


def _target_connect(s: Settings) -> psycopg.Connection:
    if not s.publish_dsn:
        raise PublishError(_NO_DSN)
    return psycopg.connect(s.publish_dsn, row_factory=dict_row, autocommit=False)


def run(settings: Settings | None = None, *, dry_run: bool = False) -> dict[str, Any]:
    """Publish the slice. Returns a summary dict; raises PublishError on refusal."""
    s = settings or get_settings()
    scope = resolve_scope(s)

    summary: dict[str, Any] = {
        "trade_date": scope["trade_date"],
        "source_max_date": scope["source_max_date"],
        "sessions": scope["sessions"],
        "isins": len(scope["isins"]),
        "universe_isins": scope.get("universe_isins", 0),
        "row_counts": {},
        "dry_run": dry_run,
    }

    # A scan whose date trails the panel means the scan did not run today. Publishing
    # it is still the right thing -- a day-old dashboard beats a blank one -- but it
    # must be recorded so the staleness banner can say so.
    if scope["source_max_date"] and scope["trade_date"] < scope["source_max_date"]:
        summary["warning"] = (
            f"latest successful scan is {scope['trade_date']} but the panel has data "
            f"to {scope['source_max_date']}: publishing the older scan"
        )
        log.warning("publish_scan_behind_panel", **{"detail": summary["warning"]})

    if dry_run:
        with source_connection(s) as conn, conn.cursor() as cur:
            for spec in _SPECS:
                cur.execute(
                    sql.SQL("SELECT count(*) AS n FROM ({q}) t").format(
                        q=_render(spec, scope)
                    )
                )
                summary["row_counts"][spec.target] = cur.fetchone()["n"]
        return summary

    # Check the target BEFORE opening the audit log. _log_start connects to the same
    # DSN, so with it unset psycopg.connect(None) raised an AttributeError that was
    # logged as an error line -- immediately above the clean "refused: PUBLISH_DSN is
    # not set" message. Two contradictory lines about the same condition, the useless
    # one first, is how a reader concludes the tool is broken rather than unconfigured.
    if not s.publish_dsn:
        raise PublishError(_NO_DSN)

    log_id = _log_start(s, scope)
    try:
        with source_connection(s) as src, _target_connect(s) as tgt:
            with tgt.cursor() as tcur:
                # One statement, so FK dependencies between targets cannot impose an
                # order we would otherwise have to hand-maintain.
                tcur.execute(
                    sql.SQL("TRUNCATE {}").format(
                        sql.SQL(", ").join(
                            sql.SQL(sp.target) for sp in _SPECS  # noqa: E501
                        )
                    )
                )

                for spec in _SPECS:
                    n = _copy_one(src, tgt, spec, scope)
                    summary["row_counts"][spec.target] = n
                    log.info("publish_table", target=spec.target, rows=n)

            tgt.commit()

        _log_finish(s, log_id, "ok", summary)
        return summary

    except Exception as exc:
        _log_finish(s, log_id, "failed", summary, error=repr(exc))
        raise


def _copy_one(
    src: psycopg.Connection, tgt: psycopg.Connection, spec: Spec, scope: dict
) -> int:
    """Stream one table source -> target without buffering it in Python.

    TEXT format, not BINARY. Binary is faster but requires the column types to match
    exactly on both sides, and they do not: several source columns are numeric where
    the slice uses double precision. Binary would either fail or, worse, misread the
    bytes. Text pays a parse cost and coerces correctly.
    """
    cols = sql.SQL(", ").join(sql.Identifier(c) for c in spec.columns)
    out_stmt = sql.SQL("COPY ({q}) TO STDOUT").format(q=_render(spec, scope))
    in_stmt = sql.SQL("COPY {t} ({c}) FROM STDIN").format(
        t=sql.SQL(spec.target), c=cols
    )

    with src.cursor() as scur, tgt.cursor() as tcur:
        with scur.copy(out_stmt) as reader, tcur.copy(in_stmt) as writer:
            for block in reader:
                writer.write(block)
        tcur.execute(
            sql.SQL("SELECT count(*) AS n FROM {}").format(sql.SQL(spec.target))
        )
        return tcur.fetchone()["n"]


# =============================================================================
# audit log -- deliberately on its own autocommit connection
# =============================================================================
def _log_start(s: Settings, scope: dict) -> int | None:
    try:
        with psycopg.connect(s.publish_dsn, row_factory=dict_row, autocommit=True) as c:
            with c.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO momentum.publish_log
                        (status, trade_date, source_max_date, sessions, isins)
                    VALUES ('running', %s, %s, %s, %s) RETURNING id
                    """,
                    (scope["trade_date"], scope["source_max_date"],
                     scope["sessions"], len(scope["isins"])),
                )
                return cur.fetchone()["id"]
    except Exception as exc:  # noqa: BLE001
        # A failure to open the log must not stop the publish -- the data matters
        # more than the bookkeeping -- but it must be loud.
        log.error("publish_log_start_failed", error=repr(exc))
        return None


def _log_finish(
    s: Settings, log_id: int | None, status: str, summary: dict,
    error: str | None = None,
) -> None:
    if log_id is None:
        return
    try:
        with psycopg.connect(s.publish_dsn, row_factory=dict_row, autocommit=True) as c:
            with c.cursor() as cur:
                cur.execute(
                    """
                    UPDATE momentum.publish_log
                       SET status = %s, finished_at = now(), row_counts = %s,
                           error = %s
                     WHERE id = %s
                    """,
                    (status, json.dumps(summary.get("row_counts", {})), error, log_id),
                )
    except Exception as exc:  # noqa: BLE001
        log.error("publish_log_finish_failed", error=repr(exc))


# =============================================================================
# read side: what the dashboard shows about its own freshness
# =============================================================================
def status(settings: Settings | None = None) -> dict[str, Any]:
    """The most recent publish attempt, for /api/health and the staleness banner.

    Reads whichever database the app is connected to, so in the cloud it reports the
    publish that produced the data being served -- and locally it reports the last
    push out. Never raises: a broken freshness check must not take down the page it
    is meant to annotate.
    """
    s = settings or get_settings()
    try:
        with source_connection(s) as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, started_at, finished_at, status, trade_date,
                       source_max_date, sessions, isins, error
                  FROM momentum.publish_log
                 ORDER BY id DESC LIMIT 1
                """
            )
            row = cur.fetchone()
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "detail": f"publish_log unreadable: {exc!r}"}

    if not row:
        return {"available": False, "detail": "no publish has ever been recorded"}

    out = dict(row)
    out["available"] = True
    fin = row.get("finished_at") or row.get("started_at")
    if isinstance(fin, dt.datetime):
        now = dt.datetime.now(dt.timezone.utc)
        if fin.tzinfo is None:
            fin = fin.replace(tzinfo=dt.timezone.utc)
        out["age_hours"] = round((now - fin).total_seconds() / 3600.0, 2)
        # 30 hours, not 24: a Monday morning view is legitimately ~60 hours from
        # Friday's publish, but a weekday gap beyond 30 means a run was missed.
        out["stale"] = out["age_hours"] > s.publish_stale_hours
    else:
        out["age_hours"] = None
        out["stale"] = True
    return out

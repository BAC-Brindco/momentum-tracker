"""Publish the serving slice from the workstation pipeline to the cloud database.

WHAT THIS IS FOR
----------------
The scan runs here, on the machine that holds the 2.6 GB adjusted panel. The
dashboard runs in the cloud so three people can open it without this machine being
reachable. This module is the one-way bridge: it copies the trailing window the
dashboard needs to RENDER, and nothing else.

Direction is strictly one-way. Nothing in the cloud is ever read back as input to a
scan, so a corrupted or stale cloud copy cannot contaminate the source of truth.

WHY IT COPIES INTO PIPELINE-SHAPED TABLES
-----------------------------------------
migrations/003_serving_slice.sql creates `momentum.*` slice tables plus views in
bronze/silver/gold that present them under the exact column names the app's SQL
already uses. So the web app is byte-identical in both places -- same queries, same
indicator code, only DATABASE_URL differs. The alternative (a "serving mode" branch
in every price query) would let the local chart and the cloud chart drift apart for
the same security on the same day, and that class of disagreement is what makes
people stop trusting a number.

ATOMICITY, AND WHY IT IS ONE TRANSACTION
----------------------------------------
Every target is truncated and refilled inside a SINGLE transaction. Two consequences
that both matter:

  * A reader either sees the whole previous publish or the whole new one. There is no
    window where the shortlist has today's rows and the chart data has yesterday's,
    which would render a candidate with a stop computed off bars that are not there.
  * A failure half-way leaves the previous publish intact. A partially-written
    dashboard that looks fine is far worse than one that is visibly a day old.

The TRUNCATE is a single multi-table statement rather than one per table, so foreign
keys between the targets cannot force an ordering problem.

WHY THE AUDIT LOG USES A SEPARATE CONNECTION
--------------------------------------------
publish_log is written on its own autocommit connection. If it shared the data
transaction, a rollback would erase the record of the failure along with the data --
and a log that only survives when the job succeeds cannot tell you why the dashboard
is stale.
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
# WHAT GETS PUBLISHED, AND WHAT DOES NOT
# =============================================================================
# Most of these are published WHOLE rather than scoped to the shortlist. That is a
# deliberate reversal of an earlier design that scoped corporate actions and ISIN
# chains to published names only. Scoping them saved about 25,000 tiny rows -- and
# introduced a whole bug class, because a chart marker for a pre-split corporate
# action lives under the OLD ISIN, so a scoping mistake makes markers vanish rather
# than error. At these sizes the saving is not worth the reasoning.
#
# Only the two genuinely large tables are scoped: eod_slice (bars) and index_daily.

_SPECS: tuple[Spec, ...] = (
    Spec(
        target="momentum.trading_calendar",
        columns=("cal_date", "is_trading_day"),
        source="SELECT cal_date, is_trading_day FROM bronze.trading_calendar",
        why="2,444 rows. Published whole because it encodes OBSERVED sessions, "
            "including the 8 weekend specials NSE ran; a weekday rule in the cloud "
            "would silently shorten every session-bounded window.",
    ),
    Spec(
        target="momentum.security",
        columns=("isin", "symbol", "name", "series", "listing_date", "status",
                 "quality_status"),
        source="""
            SELECT m.isin, m.symbol, m.name, m.series, m.listing_date, m.status,
                   q.status AS quality_status
              FROM silver.security_master m
              LEFT JOIN silver.security_quality q ON q.isin = m.isin
        """,
        why="7,092 rows, all of them. The verified-gate must be able to say 'this "
            "ISIN exists and is NOT verified'; publishing only verified names would "
            "make an unverified security indistinguishable from a typo, so the app "
            "would 404 where it must 403.",
    ),
    Spec(
        target="momentum.isin_link",
        columns=("isin", "canonical_isin"),
        source="SELECT isin, canonical_isin FROM silver.isin_link",
        why="7,089 rows. Needed so a chart stays continuous across a face-value "
            "split, which reissues the ISIN.",
    ),
    Spec(
        target="momentum.corp_action_event",
        columns=("isin", "canonical_isin", "ex_date", "type", "raw_purpose",
                 "factor_price", "ratio_num", "ratio_den", "superseded_at"),
        source="""
            SELECT isin, canonical_isin, ex_date, type, raw_purpose,
                   factor_price, ratio_num, ratio_den, superseded_at
              FROM silver.corp_action_event
        """,
        why="20,278 rows. The app filters AGM/EGM/NO_ADJUST and the date window "
            "itself, so filtering here would only create a second place for the "
            "rule to be wrong.",
    ),
    # ---------------------------------------------------------------- scoped
    Spec(
        target="momentum.index_daily",
        columns=("trade_date", "index_key", "index_name", "open", "high", "low",
                 "close"),
        source="""
            SELECT trade_date, index_key, index_name, open, high, low, close
              FROM silver.index_daily
             WHERE index_key = ANY({index_keys})
               AND trade_date >= {since}
               AND trade_date <= {upto}
        """,
        why="SCOPED. The source holds ~100 NSE indices; the dashboard reads exactly "
            "two (the benchmark and India VIX).",
    ),
    Spec(
        target="momentum.eod_slice",
        columns=("isin", "trade_date", "symbol", "series_flag", "o_adj", "h_adj",
                 "l_adj", "c_adj", "v_adj", "circuit_flag", "in_universe", "adv_20",
                 "quality_status"),
        source="""
            SELECT g.isin, g.trade_date, g.symbol, g.series_flag,
                   g.o_adj, g.h_adj, g.l_adj, g.c_adj, g.v_adj, g.circuit_flag,
                   g.in_universe, g.adv_20, q.status AS quality_status
              FROM gold.eod_adjusted g
              LEFT JOIN silver.security_quality q ON q.isin = g.isin
             WHERE g.trade_date >= {since}
               AND g.trade_date <= {upto}
               AND (g.in_universe OR g.isin = ANY({isins}))
        """,
        why="The whole tradeable universe over the window, PLUS anything ever "
            "shortlisted. The second half of that OR is not redundant: a security "
            "can leave the universe (delisted, suspended, ADV below the floor) while "
            "still appearing in an older shortlist that the churn view shows on "
            "purpose, and filtering on in_universe alone would make its chart vanish "
            "retroactively. quality_status is denormalised onto the price row so "
            "gold.tradeable_universe can be a view rather than a second copy.",
    ),
    # ------------------------------------------------- the app's own scan output
    Spec(
        target="momentum.scan_run",
        columns=("trade_date", "run_uid", "config_hash", "status", "universe_rows",
                 "gated_rows", "strong_rs_rows", "candidate_rows", "regime_state",
                 "risk_multiplier", "benchmark_symbol", "index_close", "index_sma200",
                 "index_vs_200dma", "index_rising", "breadth_pct", "vix", "vix_pctile",
                 "vix_status", "notes", "published_at"),
        source="""
            SELECT trade_date, run_uid, config_hash, status, universe_rows,
                   gated_rows, strong_rs_rows, candidate_rows, regime_state,
                   risk_multiplier, benchmark_symbol, index_close, index_sma200,
                   index_vs_200dma, index_rising, breadth_pct, vix, vix_pctile,
                   vix_status, notes, now() AS published_at
              FROM momentum.scan_run
        """,
        why="published_at is now(), i.e. when the row reached the cloud -- NOT the "
            "scan's own finished_at, which does not exist in the cloud schema. When "
            "the scan ran is answered by publish_log.",
    ),
    Spec(
        target="momentum.candidate",
        columns=("trade_date", "isin", "symbol", "rank", "series_flag",
                 "quality_status", "sector", "sector_rank", "sector_median_rs",
                 "close", "rs_score", "rs_pctile", "high52", "dist_52w_high", "atr14",
                 "adv_20", "extension_atr", "vol_vs_median", "sma20", "sma100",
                 "sma200", "rsi14", "rsi2", "adx14", "chandelier", "signals",
                 "trader_sheet", "entry_ref", "stop", "one_r", "shares",
                 "position_value", "pct_book", "risk_amount", "conviction",
                 "breach_flags"),
        source="""
            SELECT trade_date, isin, symbol, rank, series_flag, quality_status,
                   sector, sector_rank, sector_median_rs, close, rs_score, rs_pctile,
                   high52, dist_52w_high, atr14, adv_20, extension_atr, vol_vs_median,
                   sma20, sma100, sma200, rsi14, rsi2, adx14, chandelier, signals,
                   trader_sheet, entry_ref, stop, one_r, shares, position_value,
                   pct_book, risk_amount, conviction, breach_flags
              FROM momentum.candidate
        """,
        why="The target carries CHECK (quality_status = 'verified'), so an "
            "unverified row cannot even be stored in the cloud. That check is the "
            "reason to publish this table rather than recompute it there.",
    ),
    Spec(
        target="momentum.signal_hit",
        columns=("trade_date", "isin", "signal_name", "fired", "entry_ref", "stop",
                 "one_r", "meta"),
        source="""
            SELECT trade_date, isin, signal_name, fired, entry_ref, stop, one_r, meta
              FROM momentum.signal_hit
        """,
    ),
    Spec(
        target="momentum.sector_map",
        columns=("isin", "symbol", "broad_sector", "sector", "broad_industry",
                 "industry", "confidence", "match_score"),
        source="""
            SELECT isin, symbol, broad_sector, sector, broad_industry, industry,
                   confidence, match_score
              FROM momentum.sector_map
        """,
        why="Column ORDER differs from local (local puts match_method and source "
            "between industry and confidence). Explicit lists, not SELECT *.",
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
    """Decide the trade date, the ISIN set and the session window.

    Derived from the database, never from the wall clock: running this by hand at
    midnight must publish the same slice as the scheduled run, or a manual retry
    would quietly produce a different dashboard.
    """
    s = settings or get_settings()

    with source_connection(s) as conn, conn.cursor() as cur:
        # 'success' is the literal store.py writes. It is spelled inline in five
        # other places (churn, snapshot, routes x2, store) rather than living in a
        # constant; this is the sixth. Worth consolidating, but not as a side effect
        # of adding a publisher.
        #
        # The filter is load-bearing, not defensive: momentum.scan_run currently holds
        # a real status='failed' row for 2026-08-29 with candidate_rows=0. Publishing
        # max(trade_date) unfiltered would push that empty scan and the dashboard
        # would show a legitimately-computed empty shortlist for a day that failed.
        cur.execute(
            "SELECT max(trade_date) AS d FROM momentum.scan_run "
            "WHERE status = 'success'"
        )
        row = cur.fetchone()
        trade_date = row["d"] if row else None
        if trade_date is None:
            raise PublishError(
                "no successful scan_run exists, so there is nothing to publish. "
                "Run `momentum scan` first."
            )

        cur.execute("SELECT max(trade_date) AS d FROM gold.eod_adjusted")
        source_max = (cur.fetchone() or {}).get("d")

        # Every ISIN that has EVER been shortlisted. This is no longer the whole
        # scope -- eod_slice now takes the entire universe -- but it is still needed
        # as the second half of that filter's OR, to keep a delisted or suspended
        # name chartable while it is still visible in the churn view.
        cur.execute("SELECT DISTINCT isin FROM momentum.candidate ORDER BY isin")
        isins = [r["isin"] for r in cur.fetchall()]

        # Reported so the operator sees the real breadth of a publish. Counted from
        # the same predicate the spec uses, so the two cannot disagree.
        cur.execute(
            """
            SELECT count(DISTINCT isin) AS n FROM gold.eod_adjusted
             WHERE trade_date >= (
                     SELECT min(cal_date) FROM (
                       SELECT cal_date FROM bronze.trading_calendar
                        WHERE is_trading_day AND cal_date <= %s
                        ORDER BY cal_date DESC LIMIT %s) w)
               AND in_universe
            """,
            (trade_date, s.publish_sessions),
        )
        universe_isins = (cur.fetchone() or {}).get("n", 0)

        # The benchmark only needs to be in eod_slice when it is a TRADEABLE proxy.
        # On the index path it comes from index_daily instead, and an index has no
        # ISIN, so looking one up would find nothing and silently publish no
        # benchmark at all.
        if not s.benchmark_table:
            cur.execute(
                "SELECT isin FROM silver.security_master WHERE symbol = %s LIMIT 1",
                (s.benchmark,),
            )
            b = cur.fetchone()
            if b and b["isin"] not in isins:
                isins.append(b["isin"])
                log.info("publish_benchmark_isin_added", isin=b["isin"])

        if not isins:
            raise PublishError(
                "no candidate has ever been recorded, so no security would be "
                "chartable in the cloud. Refusing to publish an empty slice."
            )

        # Bound the window by SESSIONS, not calendar days. 900 calendar days is about
        # 620 sessions, which is under the 792 that history.build() loads for its
        # warm-up -- so a calendar bound would silently truncate SMA200 at the left
        # edge of every chart.
        depth = s.publish_sessions
        cur.execute(
            """
            SELECT cal_date FROM bronze.trading_calendar
             WHERE is_trading_day AND cal_date <= %s
             ORDER BY cal_date DESC LIMIT %s
            """,
            (trade_date, depth),
        )
        days = [r["cal_date"] for r in cur.fetchall()]
        if not days:
            raise PublishError(f"trading_calendar has no session at or before {trade_date}")
        since = min(days)

    index_keys = [k for k in (s.benchmark_index_key, s.vix_symbol) if k]

    return {
        "trade_date": trade_date,
        "source_max_date": source_max,
        "isins": isins,
        "universe_isins": universe_isins,
        "since": since,
        "upto": trade_date,
        "sessions": len(days),
        "index_keys": index_keys,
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
    placeholders = {
        "isins": sql.Literal(scope["isins"]),
        "since": sql.Literal(scope["since"]),
        "upto": sql.Literal(scope["upto"]),
        "index_keys": sql.Literal(scope["index_keys"]),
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

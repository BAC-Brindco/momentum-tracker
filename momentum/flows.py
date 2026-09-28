"""Sectoral liquidity: load NSDL FPI/DII flows and serve them per sector.

WHAT THIS ANSWERS
-----------------
The shortlist has a sector column and a sector-momentum rank, both computed from
price. Neither says whether real money is moving into those sectors. FPI net
investment per sector is the independent check: a sector topping the RS ranking on
price while foreign investors sold it for a month is a different proposition from one
where both agree.

THE TWO GRANULARITIES, STATED PLAINLY
-------------------------------------
FPI sector flows are FORTNIGHTLY. NSDL publishes a per-sector net investment figure
for each half-month period; the latest edition covers "August 01-15, 2026". So this
panel refreshes roughly twice a month, not daily, and every surface that shows it
carries the period label. Reading a two-week-old fortnight as today's flow would be
the obvious misuse.

DII HAS NO SECTOR BREAKDOWN. NSDL reports DII by institution type (Bank, etc.) and
the exchanges publish it as an aggregate; there is no custodial sector view behind
it. So DII is loaded market-wide only, and served under a key that says so. It is
NOT split across sectors pro-rata -- that would manufacture sectoral numbers out of
an aggregate and they would look exactly as real as the FPI ones.

THE SECTOR CROSSWALK IS DERIVED, NOT HAND-WRITTEN
-------------------------------------------------
momentum.sector_map already stores the source classification's level-2 sector, and
all 22 of those values match NSDL's current taxonomy exactly (verified 2026-09-03).
So NSDL sector -> broad_sector comes from the app's own mapping table rather than a
hardcoded dictionary that would drift from it. NSDL's pre-2021 legacy names (39 of
them, only in old editions) do not map and are stored with broad_sector NULL.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import polars as pl
import structlog

from app.config import Settings, get_settings
from app.db import connection, fetch_all

log = structlog.get_logger(__name__)

SECTOR_PARQUET = "fortnightly_sector_investments.parquet"
DII_PARQUET = "dii_daily_flows.parquet"
FPI_PARQUET = "fpi_daily_flows.parquet"

# Rows NSDL includes that are not investable sectors.
NON_SECTORS = {"Others", "Others*", "Sovereign", "Total", ""}


# ============================================================== loading
def _pick(base: Path, parquet_name: str) -> Path | None:
    """Prefer the parquet, fall back to the CSV, return None if neither exists.

    nsdl_fpi is work in progress and does not emit both formats for every report --
    dii_daily_flows currently ships as CSV only. Requiring the parquet would have
    silently dropped DII from the panel with nothing but an absent-file note.
    """
    pq = base / parquet_name
    if pq.exists():
        return pq
    csv = base / (parquet_name.rsplit(".", 1)[0] + ".csv")
    return csv if csv.exists() else None


def _read(path: Path) -> pl.DataFrame:
    if path.suffix == ".parquet":
        return pl.read_parquet(path)
    # infer_schema_length high enough to see the sparse columns; the DII file writes
    # its date as text, which the caller converts.
    return pl.read_csv(path, infer_schema_length=5000)


def _crosswalk(settings: Settings | None = None) -> dict[str, str]:
    """NSDL sector name -> broad_sector, from the app's own sector_map."""
    rows = fetch_all(
        "SELECT DISTINCT sector, broad_sector FROM momentum.sector_map "
        "WHERE sector IS NOT NULL AND broad_sector IS NOT NULL",
        settings=settings,
    )
    return {r["sector"]: r["broad_sector"] for r in rows}


def load(
    root: Path | None = None,
    editions: int | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Snapshot the latest `editions` fortnights of FPI sector flows, plus DII.

    Only recent editions by default: the panel exists to validate today's sector
    allocations, and NSDL's pre-2021 taxonomy does not crosswalk anyway.
    """
    s = settings or get_settings()
    editions = editions if editions is not None else s.flow_editions
    if not (root or s.flows_root):
        raise FileNotFoundError(
            "no flows source: pass --path (the NSDL FPI flows workflow does), or set FLOWS_ROOT"
        )
    base = Path(root or s.flows_root)
    if not base.exists():
        raise FileNotFoundError(f"flows source not found: {base}")

    cross = _crosswalk(s)
    stats: dict[str, Any] = {"source": str(base), "crosswalk_entries": len(cross)}

    # ------------------------------------------------- FPI net investment by sector
    pq = _pick(base, SECTOR_PARQUET)
    if pq is None:
        raise FileNotFoundError(f"missing {base / SECTOR_PARQUET} (and its .csv)")

    f = _read(pq)
    eq = f.filter(
        (pl.col("asset_group") == "Equity")
        & (pl.col("period_type") == "NET_INVESTMENT")
        & (~pl.col("is_total_row"))
        & (~pl.col("is_subtotal"))
        # INR crore only. The same figure is also published in USD millions, and
        # taking both would double every row.
        & (pl.col("currency") == "INR_CR")
    )
    if eq.height == 0:
        raise RuntimeError("no NET_INVESTMENT/INR_CR equity rows found in the parquet")

    # drop_nulls first: some parsed editions carry a null report_date, and sorting a
    # list containing None raises rather than sorting it last.
    if eq["report_date"].dtype == pl.Utf8:
        eq = eq.with_columns(pl.col("report_date").str.to_date(strict=False))
    for c in ("period_end", "period_start"):
        if c in eq.columns and eq[c].dtype == pl.Utf8:
            eq = eq.with_columns(pl.col(c).str.to_date(strict=False))
    eq = eq.drop_nulls("report_date")
    keep = sorted(eq["report_date"].unique().drop_nulls().to_list())[-editions:]
    eq = eq.filter(pl.col("report_date").is_in(keep))

    rows: list[dict] = []
    for r in eq.to_dicts():
        sector = (r.get("sector") or "").strip()
        if sector in NON_SECTORS:
            continue
        # period_end is the flow's own period, not the edition date: one edition
        # publishes two fortnights, and keying on report_date would collapse them.
        pe = r.get("period_end") or r.get("report_date")
        if pe is None:
            continue
        rows.append(
            {
                "period_end": pe,
                "period_start": r.get("period_start"),
                "period_label": (r.get("period_label") or "").strip() or str(pe),
                "report_date": r["report_date"],
                "nsdl_sector": sector,
                "broad_sector": cross.get(sector),
                "net_inr_cr": r.get("value"),
                "asset_group": "Equity",
                "source": SECTOR_PARQUET,
            }
        )

    # One edition can restate an earlier fortnight; the LATEST edition wins.
    rows.sort(key=lambda x: (x["period_end"], x["nsdl_sector"], x["report_date"]))
    dedup: dict[tuple, dict] = {}
    for r in rows:
        dedup[(r["period_end"], r["nsdl_sector"], r["asset_group"])] = r
    fpi_rows = list(dedup.values())

    stats["fpi_rows"] = len(fpi_rows)
    stats["fpi_periods"] = len({r["period_end"] for r in fpi_rows})
    stats["fpi_unmapped_sectors"] = sorted(
        {r["nsdl_sector"] for r in fpi_rows if r["broad_sector"] is None}
    )

    # ------------------------------------------------------- DII, market-wide only
    market_rows: list[dict] = []
    dii = _pick(base, DII_PARQUET)
    if dii is not None:
        d = _read(dii)
        d = d.filter(
            (pl.col("instrument") == "Equity") & (~pl.col("is_total_row"))
        )
        if "reporting_date" in d.columns and d["reporting_date"].dtype == pl.Utf8:
            d = d.with_columns(
                pl.col("reporting_date").str.to_date(strict=False).alias("reporting_date")
            )
        # Sum across dii_type and route: the panel wants one market-wide DII number.
        agg = (
            d.drop_nulls("reporting_date")
            .group_by("reporting_date")
            .agg(
                pl.col("net_investment_inr_cr").sum().alias("net"),
                pl.col("gross_purchases_inr_cr").sum().alias("buy"),
                pl.col("gross_sales_inr_cr").sum().alias("sell"),
            )
            .sort("reporting_date")
        )
        for r in agg.to_dicts():
            market_rows.append(
                {
                    "trade_date": r["reporting_date"],
                    "investor": "DII",
                    "instrument": "Equity",
                    "net_inr_cr": r["net"],
                    "gross_buy_inr_cr": r["buy"],
                    "gross_sell_inr_cr": r["sell"],
                    "source": DII_PARQUET,
                }
            )
        stats["dii_rows"] = len(market_rows)
        stats["dii_range"] = (
            f"{market_rows[0]['trade_date']} -> {market_rows[-1]['trade_date']}"
            if market_rows else None
        )
    else:
        stats["dii_rows"] = 0
        stats["dii_note"] = f"neither {DII_PARQUET} nor its .csv found"

    # ---------------------------------------------- FPI daily, market-wide (context)
    fpi_daily = _pick(base, FPI_PARQUET)
    if fpi_daily is not None:
        p = _read(fpi_daily)
        p = p.filter((pl.col("instrument") == "Equity") & (~pl.col("is_subtotal")))
        agg = (
            p.drop_nulls("reporting_date")
            .group_by("reporting_date")
            .agg(
                pl.col("net_investment_inr_cr").sum().alias("net"),
                pl.col("gross_purchases_inr_cr").sum().alias("buy"),
                pl.col("gross_sales_inr_cr").sum().alias("sell"),
            )
            .sort("reporting_date")
            .tail(400)
        )
        for r in agg.to_dicts():
            market_rows.append(
                {
                    "trade_date": r["reporting_date"],
                    "investor": "FPI",
                    "instrument": "Equity",
                    "net_inr_cr": r["net"],
                    "gross_buy_inr_cr": r["buy"],
                    "gross_sell_inr_cr": r["sell"],
                    "source": FPI_PARQUET,
                }
            )

    _write(fpi_rows, market_rows, s)
    stats["market_rows"] = len(market_rows)
    log.info("sector_flows_loaded", **{k: v for k, v in stats.items()
                                      if k != "fpi_unmapped_sectors"})
    return stats


def _write(fpi_rows: list[dict], market_rows: list[dict], s: Settings) -> None:
    with connection(s, writable=True) as conn, conn.cursor() as cur:
        if fpi_rows:
            cur.executemany(
                """
                INSERT INTO momentum.sector_flow (
                    period_end, period_start, period_label, report_date,
                    nsdl_sector, broad_sector, net_inr_cr, asset_group, source
                ) VALUES (
                    %(period_end)s, %(period_start)s, %(period_label)s, %(report_date)s,
                    %(nsdl_sector)s, %(broad_sector)s, %(net_inr_cr)s,
                    %(asset_group)s, %(source)s
                )
                ON CONFLICT (period_end, nsdl_sector, asset_group) DO UPDATE SET
                    period_start = EXCLUDED.period_start,
                    period_label = EXCLUDED.period_label,
                    report_date  = EXCLUDED.report_date,
                    broad_sector = EXCLUDED.broad_sector,
                    net_inr_cr   = EXCLUDED.net_inr_cr,
                    source       = EXCLUDED.source,
                    loaded_at    = now()
                """,
                fpi_rows,
            )
        if market_rows:
            cur.executemany(
                """
                INSERT INTO momentum.market_flow (
                    trade_date, investor, instrument, net_inr_cr,
                    gross_buy_inr_cr, gross_sell_inr_cr, source
                ) VALUES (
                    %(trade_date)s, %(investor)s, %(instrument)s, %(net_inr_cr)s,
                    %(gross_buy_inr_cr)s, %(gross_sell_inr_cr)s, %(source)s
                )
                ON CONFLICT (trade_date, investor, instrument) DO UPDATE SET
                    net_inr_cr        = EXCLUDED.net_inr_cr,
                    gross_buy_inr_cr  = EXCLUDED.gross_buy_inr_cr,
                    gross_sell_inr_cr = EXCLUDED.gross_sell_inr_cr,
                    source            = EXCLUDED.source,
                    loaded_at         = now()
                """,
                market_rows,
            )


# ============================================================== serving
# ============================================================== freshness
# A FORTNIGHTLY PANEL CANNOT SHOW ITS OWN STALENESS
# -------------------------------------------------
# Every other number on the dashboard is daily, so "as of" plus a date is enough to
# spot a stuck feed. This one is not: a panel labelled "August 01-15, 2026" looks
# precisely as current in mid-September as it did the day it landed, and the label
# that makes it honest is also what makes it look deliberate. The only way a reader
# can tell a fresh fortnight from a dead loader is to know NSDL's calendar and do the
# subtraction -- which nobody does while reading a dashboard.
#
# So the app does the subtraction. It derives which period should exist by now and
# compares. The failure this catches is the mundane one: load-flows silently stops
# running and the panel keeps serving a months-old fortnight with a straight face.


def period_ends_through(day: dt.date) -> list[dt.date]:
    """Every NSDL half-month period end at or before `day`, oldest first.

    NSDL's equity sector series is published per half-month: periods close on the
    15th and on the last day of each month. Derived rather than read from the data,
    because the question being asked is what SHOULD exist, and the data can only say
    what does.
    """
    out: list[dt.date] = []
    y, m = day.year, day.month
    # Two months back is enough for any lag this check tolerates, and the loop is
    # bounded so a bad clock cannot spin it.
    for _ in range(3):
        mid = dt.date(y, m, 15)
        nxt_y, nxt_m = (y + 1, 1) if m == 12 else (y, m + 1)
        eom = dt.date(nxt_y, nxt_m, 1) - dt.timedelta(days=1)
        out.extend(d for d in (mid, eom) if d <= day)
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return sorted(out)


def period_label_for(period_end: dt.date) -> str:
    """NSDL's own label shape for a period end, e.g. "August 16-31, 2026".

    Reconstructed so the banner can name the period that is MISSING -- there is no
    row to read its label from, that being the whole point.
    """
    month = period_end.strftime("%B")
    if period_end.day == 15:
        return f"{month} 01-15, {period_end.year}"
    return f"{month} 16-{period_end.day}, {period_end.year}"


def freshness(
    loaded_period_end: dt.date | None,
    market_as_of: dt.date | None = None,
    today: dt.date | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Whether the fortnightly FPI panel has advanced as it should have.

    `today` is injectable so the check is testable at a chosen date instead of only
    on the day the test happens to run.
    """
    s = settings or get_settings()
    now = today or dt.date.today()
    lag = s.flows_publication_lag_days

    # The newest period whose publication window has fully elapsed. Anything more
    # recent than this may simply not be out yet, and calling that "behind" would
    # train the operator to ignore the banner.
    due = [d for d in period_ends_through(now) if (now - d).days >= lag]
    expected = due[-1] if due else None

    behind_periods = 0
    if expected is not None and loaded_period_end is not None:
        behind_periods = sum(
            1 for d in due if d > loaded_period_end
        )
    behind = behind_periods > 0

    check_on = s.flows_check_on
    check_due = bool(check_on and now >= check_on)

    return {
        "loaded_period_end": loaded_period_end.isoformat() if loaded_period_end else None,
        "expected_period_end": expected.isoformat() if expected else None,
        "expected_period_label": period_label_for(expected) if expected else None,
        "periods_behind": behind_periods,
        "behind": behind,
        "publication_lag_days": lag,
        "checked_on": now.isoformat(),
        # The dated verification, carried through to the UI. Separate from `behind`:
        # one is "a check is due", the other is "here is the answer".
        "check_on": check_on.isoformat() if check_on else None,
        "check_due": check_due,
        "check_question": (
            "Does the fortnightly FPI panel advance on its own, or only when "
            "load-flows is run by hand?"
        ),
        "auto_update": (
            "nsdl-flows.yml scrapes NSDL and runs `load-flows` on weekdays at "
            "14:00 UTC. It writes to whichever database DATABASE_URL names, so this "
            "verdict describes the database now serving this page, not every copy."
        ),
        # The daily market-wide series comes from the same loader, so if it has also
        # stopped advancing the cause is the loader rather than NSDL's fortnightly
        # calendar. Reported together because they are diagnosed together.
        "market_as_of": market_as_of.isoformat() if market_as_of else None,
        "market_days_behind": (now - market_as_of).days if market_as_of else None,
        "verdict": (
            "behind" if behind else "current" if expected else "unknown"
        ),
        "hint": "run: momentum load-flows" if behind else None,
    }


def sector_liquidity(settings: Settings | None = None) -> dict[str, Any]:
    """The panel payload: FPI net per broad sector for the latest fortnight, plus
    the prior fortnight for direction, plus market-wide DII/FPI context.

    Aggregated to BROAD sector because that is what the shortlist's sector column
    shows. Unmapped NSDL sectors are excluded from the per-sector view and reported
    as a count, never folded into an "Other" bucket that would look like a sector.
    """
    s = settings or get_settings()

    periods = [
        r["period_end"]
        for r in fetch_all(
            "SELECT DISTINCT period_end FROM momentum.sector_flow "
            "WHERE asset_group = 'Equity' ORDER BY period_end DESC LIMIT 2",
            settings=s,
        )
    ]
    if not periods:
        return {
            "available": False,
            "hint": "run: momentum load-flows",
            "sectors": [],
            "market": None,
            # Never loaded is the most stale state there is, so the check still runs
            # and still reports which period SHOULD be here.
            "freshness": freshness(None, None, settings=s),
        }

    latest = periods[0]
    prior = periods[1] if len(periods) > 1 else None

    rows = fetch_all(
        """
        SELECT broad_sector,
               sum(net_inr_cr) FILTER (WHERE period_end = %(latest)s) AS net_latest,
               sum(net_inr_cr) FILTER (WHERE period_end = %(prior)s)  AS net_prior,
               count(*) FILTER (WHERE period_end = %(latest)s)        AS n_nsdl_sectors
          FROM momentum.sector_flow
         WHERE asset_group = 'Equity'
           AND broad_sector IS NOT NULL
           AND period_end IN (%(latest)s, %(prior)s)
         GROUP BY broad_sector
         ORDER BY 2 DESC NULLS LAST
        """,
        {"latest": latest, "prior": prior or latest},
        settings=s,
    )

    label_row = fetch_all(
        "SELECT DISTINCT period_label, period_start FROM momentum.sector_flow "
        "WHERE period_end = %s LIMIT 1",
        (latest,),
        settings=s,
    )
    label = label_row[0]["period_label"] if label_row else str(latest)

    unmapped = fetch_all(
        "SELECT count(DISTINCT nsdl_sector) AS n FROM momentum.sector_flow "
        "WHERE period_end = %s AND broad_sector IS NULL",
        (latest,),
        settings=s,
    )

    sectors = []
    for i, r in enumerate(rows, start=1):
        nl, np_ = r["net_latest"], r["net_prior"]
        sectors.append(
            {
                "rank": i,
                "sector": r["broad_sector"],
                "net_inr_cr": nl,
                "net_prior_inr_cr": np_,
                # Direction only when BOTH fortnights exist -- otherwise the arrow
                # would be comparing against nothing.
                "direction": None if (nl is None or np_ is None)
                else ("improving" if nl > np_ else "deteriorating" if nl < np_ else "flat"),
                "nsdl_sectors": r["n_nsdl_sectors"],
            }
        )

    market = fetch_all(
        """
        SELECT investor,
               sum(net_inr_cr) AS net_20d,
               max(trade_date) AS as_of
          FROM (
            SELECT investor, net_inr_cr, trade_date,
                   row_number() OVER (PARTITION BY investor ORDER BY trade_date DESC) rn
              FROM momentum.market_flow WHERE instrument = 'Equity'
          ) t
         WHERE rn <= 20
         GROUP BY investor
        """,
        settings=s,
    )

    market_as_of = max(
        (m["as_of"] for m in market if m["as_of"] is not None), default=None
    )

    return {
        "available": True,
        "period_end": latest.isoformat(),
        "period_label": label,
        "prior_period_end": prior.isoformat() if prior else None,
        "cadence": "fortnightly",
        # Whether this fortnight is the one that should be here. See freshness().
        "freshness": freshness(latest, market_as_of, settings=s),
        "sectors": sectors,
        "unmapped_nsdl_sectors": (unmapped[0]["n"] if unmapped else 0),
        "market": [
            {
                "investor": m["investor"],
                "net_20d_inr_cr": m["net_20d"],
                "as_of": m["as_of"].isoformat() if m["as_of"] else None,
                # The label the UI must show. DII is not available per sector.
                "scope": "market-wide, not sectoral",
            }
            for m in market
        ],
        "notes": {
            "cadence": "FPI sector flows are published fortnightly by NSDL, not daily.",
            "dii": (
                "DII is market-wide only. NSDL reports it by institution type and the "
                "exchanges publish an aggregate, so no sector attribution exists."
            ),
            "sign": "Negative means net selling.",
        },
    }


def sector_history(
    sector: str, periods: int = 60, settings: Settings | None = None
) -> dict[str, Any]:
    """The fortnightly FPI net-flow series for ONE broad sector.

    Shaped for a bar-plus-line chart: bars carry their own colour so the sign is
    readable without reading the axis, and the line is the same series again so a
    run of fortnights reads as a trend rather than 40 independent bars.

    A broad sector aggregates several NSDL sectors (Consumer Discretionary covers six),
    so each point is their SUM for that fortnight. `components` names them, because a
    single number for a six-sector bucket invites the question.
    """
    s = settings or get_settings()

    rows = fetch_all(
        """
        SELECT period_end, period_label, sum(net_inr_cr) AS net,
               count(*) AS n_sectors
          FROM momentum.sector_flow
         WHERE broad_sector = %(sec)s AND asset_group = 'Equity'
         GROUP BY period_end, period_label
         ORDER BY period_end DESC
         LIMIT %(n)s
        """,
        {"sec": sector, "n": periods},
        settings=s,
    )
    if not rows:
        return {"available": False, "sector": sector, "points": []}

    rows = list(reversed(rows))          # chart wants oldest-first
    comps = fetch_all(
        "SELECT DISTINCT nsdl_sector FROM momentum.sector_flow "
        "WHERE broad_sector = %s ORDER BY 1",
        (sector,),
        settings=s,
    )

    points = [
        {
            "time": r["period_end"].isoformat(),
            "value": float(r["net"]) if r["net"] is not None else 0.0,
            "label": r["period_label"],
        }
        for r in rows
        if r["net"] is not None
    ]
    vals = [p["value"] for p in points]
    pos = [v for v in vals if v > 0]
    neg = [v for v in vals if v < 0]

    return {
        "available": True,
        "sector": sector,
        "components": [c["nsdl_sector"] for c in comps],
        "points": points,
        "cadence": "fortnightly",
        "stats": {
            "periods": len(points),
            "net_total": sum(vals),
            "inflow_periods": len(pos),
            "outflow_periods": len(neg),
            "best": max(vals) if vals else None,
            "worst": min(vals) if vals else None,
            # A sector can net positive over two years while selling in most
            # fortnights, or the reverse. Both matter and neither implies the other.
            "pct_periods_positive": round(100.0 * len(pos) / len(vals), 1) if vals else None,
        },
    }

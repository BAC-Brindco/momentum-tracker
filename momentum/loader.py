"""Reading the pipeline. Every query here is read-only and every column name below
was verified against the live schema before it was written.

THE GATE IS A JOIN, NOT A FILTER
--------------------------------
gold.tradeable_universe contains only rows whose security_quality.status is
'verified' -- the pipeline rebuilds it that way nightly, and all 2,871,690 rows
carry quality_status='verified'. So candidate selection JOINS that table rather
than selecting from gold.eod_adjusted and remembering to filter. A filter can be
forgotten in a later edit; a join cannot be forgotten without the query returning
nothing, which is a loud failure rather than a silent leak of unverified names.

The one deliberate exception is the benchmark, which is not a candidate at all. It
now reads the real Nifty 50 level from silver.index_daily; when pointed at a
tradeable proxy instead it reads gold by symbol, bypassing the gate. Either way
nothing joins that frame to candidates, so it cannot leak into the shortlist.

ADJUSTED PRICES THROUGHOUT
--------------------------
o_adj/h_adj/l_adj/c_adj and v_adj -- the corporate-action-adjusted continuous
series. Never c_raw: a split would otherwise read as a 50% crash and fire every
breakdown signal at once. v_adj rather than volume for the same reason on the
volume side, since a 1:10 split multiplies raw volume by ten.
"""

from __future__ import annotations

import datetime as dt

import polars as pl
import structlog

from app.config import Settings, get_settings
from app.db import fetch_all, fetch_one

log = structlog.get_logger(__name__)

# The bar columns every downstream consumer expects, in order.
BAR_COLS = ["trade_date", "open", "high", "low", "close", "volume"]


def latest_trade_date(settings: Settings | None = None) -> dt.date | None:
    row = fetch_one(
        "SELECT max(trade_date) AS d FROM gold.eod_adjusted", settings=settings
    )
    return row["d"] if row else None


def trading_days(
    upto: dt.date, count: int, settings: Settings | None = None
) -> list[dt.date]:
    """The `count` most recent sessions at or before `upto`, oldest first.

    Taken from bronze.trading_calendar rather than counting weekdays: the pipeline
    derived it from observed data and it includes the 8 weekend special sessions NSE
    actually ran, which a weekday rule would silently drop.
    """
    rows = fetch_all(
        """
        SELECT cal_date FROM bronze.trading_calendar
         WHERE is_trading_day AND cal_date <= %s
         ORDER BY cal_date DESC LIMIT %s
        """,
        (upto, count),
        settings=settings,
    )
    return sorted(r["cal_date"] for r in rows)


def gated_universe(
    trade_date: dt.date, settings: Settings | None = None
) -> pl.DataFrame:
    """The verified + liquid candidate set for one date.

    Joining gold.tradeable_universe is what enforces 'verified'; the ADV and price
    floors and the series whitelist are the liquidity/safety gate on top.
    """
    s = settings or get_settings()
    sme_floor = s.adv_floor_sme if s.adv_floor_sme is not None else s.adv_floor

    rows = fetch_all(
        """
        SELECT u.isin, u.symbol, u.series_flag, u.adv_20, u.c_adj AS close,
               u.quality_status
          FROM gold.tradeable_universe u
         WHERE u.trade_date = %(d)s
           AND u.series_flag = ANY(%(series)s)
           AND u.c_adj >= %(price_floor)s
           AND u.adv_20 >= CASE WHEN u.series_flag IN ('SM','ST')
                                THEN %(sme_floor)s ELSE %(adv_floor)s END
         ORDER BY u.adv_20 DESC NULLS LAST
        """,
        {
            "d": trade_date,
            "series": s.universe_series,
            "price_floor": s.price_floor,
            "adv_floor": s.adv_floor,
            "sme_floor": sme_floor,
        },
        settings=s,
    )
    if not rows:
        return pl.DataFrame(
            schema={
                "isin": pl.Utf8, "symbol": pl.Utf8, "series_flag": pl.Utf8,
                "adv_20": pl.Float64, "close": pl.Float64, "quality_status": pl.Utf8,
            }
        )
    return pl.DataFrame(rows)


def load_bars(
    isins: list[str], since: dt.date, upto: dt.date, settings: Settings | None = None
) -> pl.DataFrame:
    """Adjusted daily bars for many ISINs at once, sorted by (isin, trade_date).

    One query for the whole scan rather than one per name: 1,518 candidates x ~500
    bars is ~750k rows, which polars handles in a single frame far faster than 1,518
    round trips.

    NOTE ON SERIES: an ISIN can appear in two series on the same day (EQ and BE), so
    the panel can hold two rows per (isin, trade_date). We take the row matching the
    security's own series_flag via DISTINCT ON, ordering so the universe-bearing
    series wins -- otherwise a duplicate date silently doubles the bar count and
    every rolling window is computed over the wrong span.
    """
    if not isins:
        return pl.DataFrame(
            schema={
                "isin": pl.Utf8, "trade_date": pl.Date, "open": pl.Float64,
                "high": pl.Float64, "low": pl.Float64, "close": pl.Float64,
                "volume": pl.Float64, "circuit_flag": pl.Boolean,
            }
        )

    rows = fetch_all(
        """
        SELECT DISTINCT ON (g.isin, g.trade_date)
               g.isin, g.trade_date,
               g.o_adj AS open, g.h_adj AS high, g.l_adj AS low, g.c_adj AS close,
               g.v_adj AS volume, g.circuit_flag
          FROM gold.eod_adjusted g
         WHERE g.isin = ANY(%(isins)s)
           AND g.trade_date BETWEEN %(since)s AND %(upto)s
           AND g.c_adj IS NOT NULL
         ORDER BY g.isin, g.trade_date, g.in_universe DESC, g.series
        """,
        {"isins": isins, "since": since, "upto": upto},
        settings=settings,
    )
    if not rows:
        return pl.DataFrame(
            schema={
                "isin": pl.Utf8, "trade_date": pl.Date, "open": pl.Float64,
                "high": pl.Float64, "low": pl.Float64, "close": pl.Float64,
                "volume": pl.Float64, "circuit_flag": pl.Boolean,
            }
        )
    return pl.DataFrame(rows).sort(["isin", "trade_date"])


def load_benchmark(
    since: dt.date, upto: dt.date, settings: Settings | None = None
) -> pl.DataFrame:
    """Benchmark bars. Two sources, chosen by config.

    INDEX PATH (default since 2026-09-03)
        benchmark_table is set, so the series comes from silver.index_daily -- the
        real Nifty 50 level, ingested by the pipeline from NSE's all-index close
        file. No universe gate applies because an index is not a security.

    TRADEABLE-PROXY PATH
        benchmark_table unset -> read gold.eod_adjusted BY SYMBOL. Used when the
        benchmark is an ETF such as NIFTYBEES, which has in_universe=False (the
        pipeline excludes INF* ISINs as ETF/MF) and so would return nothing through
        the gate. That is correct for a candidate and wrong for a benchmark, which is
        why this is the one place the gate is skipped. It can never leak into the
        shortlist because nothing joins this frame to candidates.

    Both paths return the same columns, so regime.py does not know which was used.
    """
    s = settings or get_settings()

    if s.benchmark_table and s.benchmark_index_key:
        rows = fetch_all(
            f"""
            SELECT trade_date, close, high, low, open, NULL::bigint AS volume
              FROM {s.benchmark_table}
             WHERE index_key = %(key)s
               AND trade_date BETWEEN %(since)s AND %(upto)s
               AND close IS NOT NULL
             ORDER BY trade_date
            """,
            {"key": s.benchmark_index_key, "since": since, "upto": upto},
            settings=s,
        )
        if not rows:
            # Loud rather than silent: an empty benchmark makes regime.py fall back
            # to neutral, and the operator should know it was a data gap and not a
            # genuinely mixed tape.
            log.warning(
                "benchmark_index_empty",
                table=s.benchmark_table, key=s.benchmark_index_key,
                since=str(since), upto=str(upto),
            )
            return pl.DataFrame(schema={"trade_date": pl.Date, "close": pl.Float64})
        return pl.DataFrame(rows).sort("trade_date")

    rows = fetch_all(
        """
        SELECT DISTINCT ON (g.trade_date)
               g.trade_date, g.c_adj AS close, g.h_adj AS high, g.l_adj AS low,
               g.o_adj AS open, g.v_adj AS volume
          FROM gold.eod_adjusted g
         WHERE g.symbol = %(sym)s
           AND g.trade_date BETWEEN %(since)s AND %(upto)s
           AND g.c_adj IS NOT NULL
         ORDER BY g.trade_date, g.in_universe DESC, g.series
        """,
        {"sym": s.benchmark, "since": since, "upto": upto},
        settings=s,
    )
    if not rows:
        return pl.DataFrame(schema={"trade_date": pl.Date, "close": pl.Float64})
    return pl.DataFrame(rows).sort("trade_date")


def load_sector_map(settings: Settings | None = None) -> pl.DataFrame:
    """ISIN -> sector, from the app's own table. Empty frame if never loaded."""
    rows = fetch_all(
        """
        SELECT isin, symbol, broad_sector, sector, broad_industry, industry,
               confidence, match_score
          FROM momentum.sector_map
        """,
        settings=settings,
    )
    if not rows:
        return pl.DataFrame(
            schema={
                "isin": pl.Utf8, "symbol": pl.Utf8, "broad_sector": pl.Utf8,
                "sector": pl.Utf8, "broad_industry": pl.Utf8, "industry": pl.Utf8,
                "confidence": pl.Utf8, "match_score": pl.Int64,
            }
        )
    return pl.DataFrame(rows)


def corp_action_marks(
    isin: str, since: dt.date, upto: dt.date, settings: Settings | None = None
) -> list[dict]:
    """Price-affecting corporate actions in a window, for chart markers.

    Chained ISINs matter here: a face-value split reissues the ISIN, so an event
    filed under the old identity belongs on the same continuous chart. We resolve
    through silver.isin_link the way the pipeline's own adjustment path does.
    """
    rows = fetch_all(
        """
        WITH chain AS (
            SELECT l2.isin
              FROM silver.isin_link l1
              JOIN silver.isin_link l2 ON l2.canonical_isin = l1.canonical_isin
             WHERE l1.isin = %(isin)s
            UNION SELECT %(isin)s
        )
        SELECT e.ex_date, e.type, e.raw_purpose, e.factor_price, e.ratio_num, e.ratio_den
          FROM silver.corp_action_event e
         WHERE (e.isin IN (SELECT isin FROM chain)
                OR e.canonical_isin IN (SELECT isin FROM chain))
           AND e.superseded_at IS NULL
           AND e.ex_date BETWEEN %(since)s AND %(upto)s
           AND e.type NOT IN ('AGM', 'EGM', 'NO_ADJUST')
         ORDER BY e.ex_date
        """,
        {"isin": isin, "since": since, "upto": upto},
        settings=settings,
    )
    return [dict(r) for r in rows]


def volume_extras(
    isin: str, since: dt.date, upto: dt.date, settings: Settings | None = None
) -> dict[dt.date, dict]:
    """Delivery % and turnover (Rs) per session, keyed by trade date.

    Hover detail for the volume pane only. Same DISTINCT ON rule as load_bars, so the
    row a tooltip describes is the row the bar was drawn from.
    """
    rows = fetch_all(
        """
        SELECT DISTINCT ON (g.trade_date)
               g.trade_date, g.deliv_pct, g.turnover
          FROM gold.eod_adjusted g
         WHERE g.isin = %(isin)s
           AND g.trade_date BETWEEN %(since)s AND %(upto)s
           AND g.c_adj IS NOT NULL
         ORDER BY g.trade_date, g.in_universe DESC, g.series
        """,
        {"isin": isin, "since": since, "upto": upto},
        settings=settings,
    )
    return {
        r["trade_date"]: {
            "deliv_pct": float(r["deliv_pct"]) if r["deliv_pct"] is not None else None,
            "turnover": float(r["turnover"]) if r["turnover"] is not None else None,
        }
        for r in rows
    }


def security_meta(isin: str, settings: Settings | None = None) -> dict | None:
    row = fetch_one(
        """
        SELECT m.isin, m.symbol, m.name, m.series, m.listing_date, m.status,
               q.status AS quality_status
          FROM silver.security_master m
          LEFT JOIN silver.security_quality q ON q.isin = m.isin
         WHERE m.isin = %s
        """,
        (isin,),
        settings=settings,
    )
    return dict(row) if row else None

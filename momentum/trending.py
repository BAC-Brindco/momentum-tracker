"""Trending sectors: how each sector's members actually MOVED, over 1D / 1W / 1M.

WHAT THIS ANSWERS, AND WHY IT IS NOT THE OTHER TWO SECTOR SURFACES
------------------------------------------------------------------
The dashboard already had two sector views and neither answers "which sectors are
moving right now":

  * the shortlist's sector_rank is a MEDIAN RS PERCENTILE over a 126-day lookback
    that deliberately SKIPS the last five sessions (selection.py). It is built to be
    slow and to ignore this week on purpose -- so it cannot report today.
  * sectoral liquidity is NSDL FPI net investment, FORTNIGHTLY, and about flow of
    money rather than price.

This module is the third, missing question: realised price change per sector over
1 day, 1 week and 1 month, with the advance/decline split. It is the fast counterpart
to sector_rank, and reading them together is the point -- a sector leading on 126-day
RS but red over the last week is rolling over, and neither number alone says so.

EQUAL-WEIGHTED MEDIAN, NOT CAP-WEIGHTED. THIS WILL NOT MATCH GROWW OR NSE
--------------------------------------------------------------------------
The headline per sector is the MEDIAN member's percentage change. Median rather than
mean for the same reason selection.sector_ranking uses it: one 20% mover would carry
an otherwise flat sector to the top of a mean ranking, and the panel would report
leadership that one name manufactured.

There is no market-cap weighting because this database has no share count or free
float -- silver.security_master carries neither. So this is explicitly "what the
typical member of this sector did", which is a DIFFERENT statistic from a cap-weighted
sector index. A published sector index (Groww, NSE, or anyone else's) will disagree
with these numbers, sometimes by a lot when a sector's largest name diverges from its
median. The payload says so in `basis`, and the UI prints it, because a number that
looks like a sector index but is not one is worse than no number.

THE POPULATION IS THE GATED UNIVERSE, NOT EVERY LISTED NAME
-----------------------------------------------------------
Members come from loader.gated_universe: verified quality, on the series whitelist,
above the ADV and price floors. So this reports what the sector's TRADEABLE names
did. Ranking over every listed name would put suspended shells and ₹2 illiquids in
the median, which is how a "sector" goes green on prints nobody can transact at.
That choice also makes this panel consistent with breadth_pct and rs_pctile, which
are computed on the same gated set -- three numbers on one screen measured over
three different populations would be indefensible.

A MISSING BAR IS AN EXCLUSION, NOT A ZERO
-----------------------------------------
A name with no row on an anchor date (halted, newly listed, or just not traded that
session) has NO return for that horizon and is dropped from that horizon's median --
never treated as 0%, which would drag the median toward flat and make a moving sector
look asleep. Each horizon therefore carries its own member count, and they differ.

FOUR GRANULARITIES, AND A COLUMN-NAMING TRAP
--------------------------------------------
momentum.sector_map stores the full NSE/AMFI four-level taxonomy and all four levels
are 100% populated, so all four are selectable. `broad` is the default because it is
what the shortlist's sector column and the liquidity panel both show, so the page
agrees with itself until you ask for more.

THE TRAP: the workbook's column names are off by one from NSE's level names.

    level key   sector_map column   NSE's name for it    buckets
    broad       broad_sector        Macro-Economic          12
    sector      sector              Sector                  22
    industry    broad_industry      Industry                58
    basic       industry            Basic Industry         184

So the column called `industry` is NSE's BASIC industry, and NSE's `Industry` lives in
the column called `broad_industry`. Reading those two the obvious way silently gives
you the wrong granularity -- the numbers still render, they just describe a different
partition than the label claims. The LEVELS table below is the single place that
mapping is written down.

The finer levels are what a published trending-sectors board shows: names like
"Leather And Leather Products", "Education" and "Footwear" are Basic Industry, while
"Realty", "Gas" and "Cement & Cement Products" are Industry.

THIN BUCKETS ARE THE PRICE OF GRANULARITY, AND ARE NOT HIDDEN
-------------------------------------------------------------
At Basic Industry the median bucket holds 8 gated names and 106 of 184 hold fewer
than `min_sector_members`. That is a real property of a 184-way partition of ~1,400
names, not a defect to paper over, and it is the same statistical objection
`min_sector_members` already encodes: a median over four names is noise.

So there is ONE threshold, not a second looser one invented for the fine levels --
that would relocate the arbitrariness rather than remove it. Every row is returned,
rows below the floor carry `thin`, `thin_rows` counts them, and the UI offers to hide
them. The operator decides what to trust; the payload does not decide for them.
"""

from __future__ import annotations

import datetime as dt
import statistics
from typing import Any

import structlog

from app.config import Settings, get_settings
from app.db import fetch_all

from . import loader

log = structlog.get_logger(__name__)

# Horizon -> sessions back. Trading sessions, not calendar days: "1W" over a week
# with a holiday in it is 4 sessions of movement, and counting calendar days would
# compare against a date the market never traded.
#
# 21 for a month rather than 20 or 22: it is the conventional count of NSE sessions
# in a month and it is what `vol_vs_median` and the ADV window already use.
HORIZONS: tuple[tuple[str, int], ...] = (("d1", 1), ("w1", 5), ("m1", 21))

HORIZON_LABEL = {"d1": "1D", "w1": "1W", "m1": "1M"}

# A move smaller than this counts as unchanged in the advance/decline split. NSE
# prices tick to 0.05, so a ₹2,000 name moving one tick is 0.0025% -- calling that an
# advance would make the split meaningless on expensive names.
FLAT_EPS_PCT = 0.01

# The four granularities, and the ONLY place the column-vs-NSE-name mapping is
# written down. See the docstring: `broad_industry` is NSE's Industry and `industry`
# is NSE's Basic Industry, which is the wrong way round from what the names suggest.
#
# (key, sector_map column, UI label, what NSE calls it)
LEVELS: tuple[tuple[str, str, str, str], ...] = (
    ("broad",    "broad_sector",   "Broad",    "Macro-Economic Sector"),
    ("sector",   "sector",         "Sector",   "Sector"),
    ("industry", "broad_industry", "Industry", "Industry"),
    ("basic",    "industry",       "Basic",    "Basic Industry"),
)

LEVEL_COLUMN = {k: col for k, col, _, _ in LEVELS}
DEFAULT_LEVEL = "broad"

# Below this many members a sector's median is noise. Mirrors
# settings.min_sector_members, which gates the same judgement for sector_rank -- the
# two must not disagree about which sectors are big enough to have an opinion.
# Sectors under it are still RETURNED, flagged `thin`, because hiding them would make
# the member counts on screen not add up to the universe.


def _anchor_date(settings: Settings | None = None) -> dt.date | None:
    """The newest session this panel can actually be computed for.

    NOT loader.latest_trade_date(). That is the newest session in the PRICE panel, and
    the two tables move independently: the pipeline writes gold.eod_adjusted daily and
    rebuilds gold.tradeable_universe separately, so the universe routinely lags by a
    session or more. Observed locally while building this: prices reached 2026-09-11
    and the universe stopped at 2026-09-08.

    Anchoring on the price panel therefore produced an EMPTY gated universe and the
    whole panel vanished from the dashboard with available=False -- no error, no
    explanation, just a missing section, on any day the universe rebuild ran late.
    That is the silent-disappearance failure this codebase refuses everywhere else.

    So the anchor is the newest session the universe covers, which is by construction
    a date the gate can be evaluated on. It is also the date the scan used, so the
    panel's as_of agrees with the shortlist's instead of being a day ahead of it -- and
    when the price panel is newer, the dashboard's existing staleness banner already
    says so.
    """
    row = fetch_all(
        "SELECT max(trade_date) AS d FROM gold.tradeable_universe", settings=settings
    )
    return row[0]["d"] if row and row[0]["d"] else None


def _anchor_dates(
    trade_date: dt.date, settings: Settings | None = None
) -> dict[str, dt.date | None]:
    """The session to compare against for each horizon, plus the base date.

    Read from bronze.trading_calendar via loader.trading_days so a holiday week
    compares against a session that actually traded.
    """
    deepest = max(n for _, n in HORIZONS)
    sessions = loader.trading_days(trade_date, deepest + 1, settings)
    if not sessions or sessions[-1] != trade_date:
        # trade_date itself is not in the calendar as a trading day. Serve nothing
        # rather than silently anchoring on the wrong session.
        return {"base": None}
    out: dict[str, dt.date | None] = {"base": trade_date}
    for key, n in HORIZONS:
        idx = len(sessions) - 1 - n
        out[key] = sessions[idx] if idx >= 0 else None
    return out


def _closes(
    isins: list[str], dates: list[dt.date], settings: Settings | None = None
) -> dict[tuple[str, dt.date], float]:
    """Adjusted closes for many ISINs on a handful of specific dates.

    Four anchor dates rather than the whole 22-session window: the medians only need
    the endpoints, and pulling the window would be ~58,000 rows to compute 12 numbers.
    """
    if not isins or not dates:
        return {}
    rows = fetch_all(
        """
        SELECT isin, trade_date, c_adj
          FROM gold.eod_adjusted
         WHERE isin = ANY(%(isins)s) AND trade_date = ANY(%(dates)s)
           AND c_adj IS NOT NULL
        """,
        {"isins": isins, "dates": dates},
        settings=settings,
    )
    return {(r["isin"], r["trade_date"]): float(r["c_adj"]) for r in rows}


def _sector_of(settings: Settings | None = None) -> dict[str, dict[str, str | None]]:
    """ISIN -> {level key: label} for all four levels, from the app's own table.

    All four are read in one query even though a request renders one, because the
    query is keyed by nothing and returns 2,806 rows: fetching one column at a time
    would be four round trips for the same page of data.
    """
    cols = ", ".join(sorted({col for _, col, _, _ in LEVELS}))
    rows = fetch_all(
        f"SELECT isin, {cols} FROM momentum.sector_map", settings=settings
    )
    return {
        r["isin"]: {key: r[col] for key, col, _, _ in LEVELS} for r in rows
    }


def _aggregate(
    members: list[dict[str, Any]], level: str, min_members: int
) -> list[dict[str, Any]]:
    """Group per-name changes into per-sector rows, ranked by the 1D median.

    Ranked on 1D to match what the panel leads with; the UI re-sorts client-side for
    the other horizons off the same payload rather than refetching.
    """
    buckets: dict[str, list[dict[str, Any]]] = {}
    for m in members:
        sec = m["sector"].get(level)
        if not sec:
            # Unmapped names are EXCLUDED, never bucketed as "Unknown" -- that would
            # invent a peer group of unrelated companies which could then top the
            # ranking. Same rule as selection.py.
            continue
        buckets.setdefault(sec, []).append(m)

    out: list[dict[str, Any]] = []
    for sec, rows in buckets.items():
        entry: dict[str, Any] = {
            "sector": sec,
            "members": len(rows),
            "thin": len(rows) < min_members,
        }

        for key, _ in HORIZONS:
            vals = [r["chg"][key] for r in rows if r["chg"][key] is not None]
            entry[f"median_{key}"] = (
                round(statistics.median(vals), 2) if vals else None
            )
            # Per horizon, because they differ: a name listed three weeks ago has a
            # 1D and 1W change but no 1M change.
            entry[f"n_{key}"] = len(vals)

        d1 = [r["chg"]["d1"] for r in rows if r["chg"]["d1"] is not None]
        entry["advances"] = sum(1 for v in d1 if v > FLAT_EPS_PCT)
        entry["declines"] = sum(1 for v in d1 if v < -FLAT_EPS_PCT)
        entry["unchanged"] = sum(1 for v in d1 if abs(v) <= FLAT_EPS_PCT)

        # Breadth within the sector, which is the question the adv/dec split is
        # really asking: is the whole sector moving, or two names and a lot of noise?
        entry["advance_pct"] = (
            round(100.0 * entry["advances"] / len(d1), 1) if d1 else None
        )

        movers = sorted(
            (r for r in rows if r["chg"]["d1"] is not None),
            key=lambda r: r["chg"]["d1"],
            reverse=True,
        )
        # Three each way, named, so a sector's number can be checked against the
        # names that produced it instead of being taken on faith.
        entry["top"] = [
            {"symbol": r["symbol"], "chg_pct": round(r["chg"]["d1"], 2)}
            for r in movers[:3]
        ]
        entry["bottom"] = [
            {"symbol": r["symbol"], "chg_pct": round(r["chg"]["d1"], 2)}
            for r in movers[-3:][::-1]
        ]
        out.append(entry)

    out.sort(key=lambda e: (e["median_d1"] is None, -(e["median_d1"] or 0.0)))
    for i, e in enumerate(out, start=1):
        e["rank"] = i
    return out


def level_meta(settings: Settings | None = None) -> list[dict[str, Any]]:
    """The selectable levels, for the UI's control. Bucket counts come from the
    classification table so the label can say how fine the level actually is."""
    # One query, four counts. A query per level would be four round trips to describe
    # a control that never changes between deploys.
    select = ", ".join(
        f"count(DISTINCT {col}) AS {key}" for key, col, _, _ in LEVELS
    )
    rows = fetch_all(f"SELECT {select} FROM momentum.sector_map", settings=settings)
    counts = dict(rows[0]) if rows else {k: 0 for k, _, _, _ in LEVELS}
    return [
        {"key": k, "label": lbl, "nse_name": nse, "column": col, "buckets": counts[k]}
        for k, col, lbl, nse in LEVELS
    ]


def sector_trends(
    trade_date: dt.date | None = None,
    level: str = DEFAULT_LEVEL,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Per-sector realised price change over 1D / 1W / 1M at one granularity.

    ONE level per call rather than all four in a single payload. Four levels is 276
    sector rows with their named movers -- roughly 120 KB -- and the dashboard renders
    12 of them on load. So the level is a request parameter and each is cached
    separately; the frontend keeps what it has already fetched so re-selecting a level
    is still instant.
    """
    s = settings or get_settings()
    if level not in LEVEL_COLUMN:
        raise ValueError(
            f"unknown level {level!r}; expected one of {sorted(LEVEL_COLUMN)}"
        )

    d = trade_date or _anchor_date(s)
    if d is None:
        return {
            "available": False,
            "reason": "the adjusted price panel is empty",
            "level": level,
            "rows": [],
        }

    anchors = _anchor_dates(d, s)
    if anchors.get("base") is None:
        return {
            "available": False,
            "reason": f"{d} is not a trading session in bronze.trading_calendar",
            "level": level,
            "rows": [],
        }

    universe = loader.gated_universe(d, s)
    if universe.is_empty():
        return {
            "available": False,
            "reason": (
                f"no name cleared the liquidity gate on {d} -- "
                "gold.tradeable_universe may not be built for this session yet"
            ),
            "as_of": d.isoformat(),
            "level": level,
            "rows": [],
        }

    isins = universe["isin"].to_list()
    symbol_of = dict(zip(isins, universe["symbol"].to_list()))
    sector_of = _sector_of(s)

    wanted = [v for k, v in anchors.items() if v is not None]
    closes = _closes(isins, sorted(set(wanted)), s)

    members: list[dict[str, Any]] = []
    for isin in isins:
        base = closes.get((isin, d))
        if base is None:
            continue
        chg: dict[str, float | None] = {}
        for key, _ in HORIZONS:
            anchor = anchors.get(key)
            prior = closes.get((isin, anchor)) if anchor else None
            # A zero or negative prior close is not a price; dividing by it would
            # emit an infinity into a median.
            chg[key] = (
                round(100.0 * (base / prior - 1.0), 4)
                if (prior is not None and prior > 0)
                else None
            )
        members.append(
            {
                "isin": isin,
                "symbol": symbol_of.get(isin),
                "sector": sector_of.get(isin, {"broad": None, "detailed": None}),
                "chg": chg,
            }
        )

    rows = _aggregate(members, level, s.min_sector_members)

    mapped = sum(1 for m in members if m["sector"].get(level))
    thin_rows = sum(1 for r in rows if r["thin"])
    log.info(
        "sector_trends_built",
        trade_date=str(d),
        level=level,
        universe=len(members),
        mapped=mapped,
        buckets=len(rows),
        thin=thin_rows,
    )

    return {
        "available": True,
        "as_of": d.isoformat(),
        "anchors": {
            k: (v.isoformat() if v else None) for k, v in anchors.items() if k != "base"
        },
        "horizons": [
            {"key": k, "label": HORIZON_LABEL[k], "sessions": n} for k, n in HORIZONS
        ],
        "level": level,
        "level_label": next(lbl for k, _, lbl, _ in LEVELS if k == level),
        "level_nse_name": next(nse for k, _, _, nse in LEVELS if k == level),
        "levels": level_meta(s),
        "rows": rows,
        "universe_members": len(members),
        "unmapped_members": len(members) - mapped,
        # The price panel can be ahead of the universe build. Reported so "this is
        # not today's move" is readable rather than something a viewer has to infer.
        "panel_latest": (
            loader.latest_trade_date(s).isoformat()
            if loader.latest_trade_date(s) else None
        ),
        "min_sector_members": s.min_sector_members,
        # Counted rather than filtered. At Basic Industry most buckets fall below the
        # floor, which is a real property of a 184-way split of ~1,400 names; the UI
        # offers to hide them and the operator decides.
        "thin_rows": thin_rows,
        # Printed by the UI. The panel looks like a sector-index board and is not one;
        # saying so next to the numbers is cheaper than an argument about why these
        # disagree with a published index.
        "basis": (
            "Median member's percentage change, equal-weighted, over the verified and "
            "liquid universe. NOT a market-cap-weighted sector index, so these will "
            "differ from published sector indices -- this database has no share count "
            "or free float to weight by."
        ),
        "notes": {
            "population": (
                "Members are the gated universe: verified quality, series whitelist, "
                "above the ADV and price floors. Same population as breadth_pct and "
                "rs_pctile."
            ),
            "missing": (
                "A name with no bar on an anchor session is excluded from that "
                "horizon, never counted as 0% -- so member counts differ per horizon."
            ),
            "granularity": (
                "Finer levels split the same universe into more buckets, so their "
                "medians rest on fewer names: at Basic Industry the typical bucket "
                "holds about 8 gated names. Rows below min_sector_members are marked "
                "thin rather than hidden."
            ),
            "vs_sector_rank": (
                "The shortlist's sector_rank is a 126-day median RS that skips the "
                "last five sessions. It is a slow number by design and will disagree "
                "with 1D and 1W here; the disagreement is the signal."
            ),
        },
    }

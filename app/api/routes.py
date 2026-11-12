"""The API. All JSON, verified universe only, adjusted prices.

EMPTY STATE IS AN ANSWER, NOT AN ERROR
--------------------------------------
When no scan has been computed, /api/scan returns 200 with an empty list and
`scan_available: false` plus a hint naming the command to run. A 404 or 500 here
would make the frontend show an error page for a situation that is simply "not yet
run", and the operator would go looking for a bug instead of typing one command.

A REQUEST FOR AN UNVERIFIED NAME IS A 403, NOT A 404
----------------------------------------------------
The security exists; we are refusing to serve it. 404 would imply the ISIN is
unknown and send someone hunting for a data gap that is not there. The message names
the actual quality status so the reason is actionable.
"""

from __future__ import annotations

import datetime as dt

import structlog
from pydantic import BaseModel
from fastapi import APIRouter, HTTPException, Query

from app.config import build_info, get_settings
from app.db import fetch_all, fetch_one
from momentum import cache as cache_mod
from momentum import factors as factors_mod
from momentum import history as history_mod
from momentum import loader, sizing
from momentum import news as news_mod
from momentum.regime import (
    POLICIES,
    verdict_breadth,
    verdict_trend,
    verdict_vix,
    vix_bands,
    benchmark_caveat,
    inputs_disagree,
)
from momentum import snapshot as snapshot_mod
from momentum.signals import registry
from momentum.snapshot import NoData, NotVerified

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/api")

RECOMPUTE_HINT = "run: momentum recompute-scan"


def _latest_scan_row(trade_date: dt.date | None = None) -> dict | None:
    if trade_date:
        return fetch_one(
            "SELECT * FROM momentum.scan_run WHERE trade_date = %s AND status = 'success'",
            (trade_date,),
        )
    return fetch_one(
        "SELECT * FROM momentum.scan_run WHERE status = 'success' "
        "ORDER BY trade_date DESC LIMIT 1"
    )


@router.get("/health")
def health() -> dict:
    """Whether this instance can actually serve, and if not, why.

    STATUS IS DERIVED, NOT ASSUMED
    ------------------------------
    It used to be the literal "ok", downgraded to "degraded" only when a query
    RAISED. So a freshly migrated database -- correct schema, zero rows -- reported
    healthy. That is the exact failure this whole app is built to refuse: a component
    asserting its own wellbeing while having nothing to serve. Found by pointing the
    app at a schema-only database, which is what a new cloud deployment looks like
    before its first backfill.

    Three values, because a monitor needs to tell them apart:
        no_data   nothing to serve at all -- the panel is empty
        degraded  data present but behind, or the DB is unreachable
        ok        panel present, a scan exists, and the scan covers the panel

    `reasons` is always a list so a caller never has to infer the cause from the
    absence of a field.
    """
    s = get_settings()
    out: dict = {
        "status": "ok",
        "app": "momentum-tracker",
        # Which commit is serving this response. Reported so "is the new version
        # live?" and "are we both on the same build?" are answerable by reading a
        # string, rather than by hunting for a feature that may be missing because of
        # a stale cached index.html. See config.build_info.
        "build": build_info(),
        "read_only_on_pipeline": True,
        "benchmark": s.benchmark,
        "reasons": [],
    }
    try:
        latest = loader.latest_trade_date(s)
        out["pipeline_latest_trade_date"] = latest.isoformat() if latest else None
        row = _latest_scan_row()
        out["scan_available"] = row is not None
        out["scan_trade_date"] = row["trade_date"].isoformat() if row else None
        out["scan_is_current"] = bool(row and latest and row["trade_date"] == latest)
        sec = fetch_one("SELECT count(*) AS n FROM momentum.sector_map")
        out["sector_map_rows"] = sec["n"] if sec else 0
        out["db"] = "ok"

        if latest is None:
            out["status"] = "no_data"
            out["reasons"].append(
                "the adjusted price panel is empty -- run the EOD pipeline "
                "(or its backfill) against this database"
            )
        elif row is None:
            out["status"] = "no_data"
            out["reasons"].append(
                "the panel has data but no successful scan exists -- run "
                "`momentum recompute-scan`"
            )
        elif not out["scan_is_current"]:
            out["status"] = "degraded"
            out["reasons"].append(
                f"the newest scan is {out['scan_trade_date']} but the panel reaches "
                f"{out['pipeline_latest_trade_date']}: the shortlist is stale"
            )

        # Not status-affecting: the shortlist is still correct without it, only the
        # sector column and the liquidity panel go blank. Reported so the blankness
        # is explained rather than mysterious.
        if out["sector_map_rows"] == 0:
            out["reasons"].append(
                "no sector map loaded, so sector labels and sector liquidity are "
                "unavailable -- run `momentum load-sectors`"
            )
    except Exception as exc:  # noqa: BLE001 -- health must report, not raise
        out["status"] = "degraded"
        out["db"] = f"{type(exc).__name__}: {exc}"
        out["reasons"].append(f"database unreachable: {type(exc).__name__}")
    return out


@router.get("/regime")
def regime() -> dict:
    cached = cache_mod.read("regime")
    if cached is not None:
        return cached
    s = get_settings()
    row = _latest_scan_row()
    if row is None:
        return {
            "state": "unknown",
            "risk_multiplier": 0.0,
            "benchmark": s.benchmark,
            "index_vs_200dma": None,
            "index_rising": None,
            "breadth_pct": None,
            "vix": None,
            "vix_pctile": None,
            "vix_status": "unavailable",
            "vix_verdict": None,
            "vix_bands": vix_bands(s),
            "as_of": None,
            "scan_available": False,
            "reason": f"no scan on record -- {RECOMPUTE_HINT}",
            "policy": s.regime_policy,
            "policy_options": list(POLICIES),
            "trend_verdict": None,
            "breadth_verdict": None,
            "mixed": False,
            "benchmark_is_proxy": s.benchmark_is_proxy,
            "benchmark_caveat": benchmark_caveat(s),
        }
    trend_v = verdict_trend(row["index_vs_200dma"], row["index_rising"])
    breadth_v = verdict_breadth(row["breadth_pct"])
    return {
        "state": row["regime_state"],
        "risk_multiplier": row["risk_multiplier"],
        "benchmark": row["benchmark_symbol"],
        "index_close": row["index_close"],
        "index_sma200": row["index_sma200"],
        "index_vs_200dma": row["index_vs_200dma"],
        "index_rising": row["index_rising"],
        "breadth_pct": row["breadth_pct"],
        "vix": row["vix"],
        "vix_pctile": row["vix_pctile"],
        "vix_status": row["vix_status"],
        # Which percentile band the reading sits in. Classified HERE, not in the
        # frontend, because the `extreme` edge is s.vix_extreme_pctile -- the same
        # threshold that gates risk_on off below. A colour re-derived in the browser
        # could disagree with the rule that actually moved position sizes.
        "vix_verdict": verdict_vix(row["vix_pctile"], row["vix_status"]),
        "vix_bands": vix_bands(s),
        "as_of": row["trade_date"].isoformat(),
        "scan_available": True,
        "config_hash": row["config_hash"],
        "reason": row["notes"] or "",
        # --- how the call was reached. Recomputed from the stored raw inputs rather
        # --- than stored separately, so it can never drift from index/breadth.
        "policy": s.regime_policy,
        "policy_options": list(POLICIES),
        "trend_verdict": trend_v,
        "breadth_verdict": breadth_v,
        "mixed": inputs_disagree(trend_v, breadth_v),
        "benchmark_is_proxy": s.benchmark_is_proxy,
        "benchmark_caveat": benchmark_caveat(s),
    }


def _with_deals(cands: list[dict]) -> list[dict]:
    """Attach recent deals and upcoming corporate actions to candidates. Both change
    after the scan was cached (deals re-check at 09:30 and 10:30; announcements land
    any time), so they are joined at read time rather than frozen into the cache."""
    try:
        from momentum import deals as deals_mod

        m = deals_mod.recent_for_symbols([c.get("symbol") for c in cands])
    except Exception as exc:  # noqa: BLE001
        log.warning("deals_annotate_failed", error=repr(exc))
        m = {}
    try:
        from momentum import pipeline

        up = pipeline.upcoming_for([c.get("isin") for c in cands if c.get("isin")])
    except Exception as exc:  # noqa: BLE001
        log.warning("corp_upcoming_failed", error=repr(exc))
        up = {}
    return [
        {**c, "deals": m.get(c.get("symbol"), []), "corp_upcoming": up.get(c.get("isin"), [])}
        for c in cands
    ]


@router.get("/scan")
def scan(
    limit: int = Query(50, ge=1, le=500),
    trade_date: dt.date | None = None,
) -> dict:
    # Cached at the maximum limit and sliced here. Caching per limit would multiply
    # the build by every value the frontend might send for a payload small enough
    # that over-fetching once a day is free. Only the DEFAULT date is cached: an
    # explicit trade_date is a historical query, which is rare and can pay live cost.
    if trade_date is None:
        cached = cache_mod.read("scan")
        if cached is not None:
            out = dict(cached)
            out["candidates"] = _with_deals((out.get("candidates") or [])[:limit])
            return out
    row = _latest_scan_row(trade_date)
    if row is None:
        return {
            "as_of": None,
            "scan_available": False,
            "hint": RECOMPUTE_HINT,
            "candidates": [],
            "risk": None,
            "counts": None,
        }

    d = row["trade_date"]
    rows = fetch_all(
        """
        SELECT rank, isin, symbol, series_flag, quality_status, sector, sector_rank,
               sector_median_rs, close, rs_score, rs_pctile, dist_52w_high, atr14,
               adv_20, extension_atr, vol_vs_median, signals, trader_sheet,
               entry_ref, stop, one_r, shares, position_value, pct_book, risk_amount,
               conviction, breach_flags
          FROM momentum.candidate
         WHERE trade_date = %s
         ORDER BY rank
         LIMIT %s
        """,
        (d, limit),
    )

    # Sparkline closes for every row in ONE query. Batched deliberately: the
    # alternative is one /api/history call per row, each ~40KB, to draw an 80px line.
    sparks = {}
    try:
        from momentum import sparkline

        sparks = sparkline.for_isins([r["isin"] for r in rows], d)
    except Exception as exc:  # noqa: BLE001
        log.warning("sparkline_failed", error=repr(exc))

    # Per-ISIN newness, computed once for the date rather than per row.
    marks = {}
    try:
        from momentum import churn

        marks = churn.annotate(d)
    except Exception as exc:  # noqa: BLE001
        log.warning("churn_annotate_failed", error=repr(exc))

    candidates = [
        {
            **r,
            "spark": sparks.get(r["isin"]),
            **(marks.get(r["isin"]) or {
                "is_new": None, "days_on_list": None,
                "first_seen": None, "rank_change": None,
            }),
            # canonical_name/label_for tolerate ids from scans stored before a
            # signal was renamed; see registry.LEGACY_SIGNAL_NAMES.
            "signals": [registry.canonical_name(x) for x in (r["signals"] or [])],
            "signal_labels": [registry.label_for(x) for x in (r["signals"] or [])],
            "timing_signals": registry.timing_fired(
                [registry.canonical_name(x) for x in (r["signals"] or [])]
            ),
            "is_sme": r["series_flag"] in ("SM", "ST"),
            "as_of": d.isoformat(),
        }
        for r in rows
    ]

    # Risk footer is computed over ALL candidates for the date, not just the page,
    # or "prospective heat" would shrink as you paged.
    all_rows = fetch_all(
        "SELECT pct_book, risk_amount, sector FROM momentum.candidate WHERE trade_date = %s",
        (d,),
    )
    return {
        "as_of": d.isoformat(),
        "scan_available": True,
        "stale": _is_stale(d),
        "config_hash": row["config_hash"],
        "regime_state": row["regime_state"],
        "risk_multiplier": row["risk_multiplier"],
        "counts": {
            "universe_rows": row["universe_rows"],
            "gated_rows": row["gated_rows"],
            "strong_rs_rows": row["strong_rs_rows"],
            "candidate_rows": row["candidate_rows"],
        },
        "risk": sizing.prospective_heat([dict(r) for r in all_rows]),
        "candidates": _with_deals(candidates),
        "notes": row["notes"],
    }


def _is_stale(scan_date: dt.date) -> bool:
    """Is the newest pipeline session newer than the scan we are serving?

    Surfaced so the dashboard can say "prices moved since this scan" rather than
    silently presenting yesterday's shortlist as today's.
    """
    latest = loader.latest_trade_date()
    return bool(latest and latest > scan_date)


@router.get("/snapshot/{isin}")
def snapshot(isin: str, trade_date: dt.date | None = None) -> dict:
    if trade_date is None:
        cached = cache_mod.read(f"snapshot:{isin.strip().upper()}")
        if cached is not None:
            return cached
    try:
        return snapshot_mod.build(isin.strip().upper(), trade_date)
    except NotVerified as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except NoData as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/history/{isin}")
def history(
    isin: str,
    date_from: dt.date | None = Query(None, alias="from"),
    date_to: dt.date | None = Query(None, alias="to"),
) -> dict:
    # Only the full default window is cached. A custom from/to is a deliberate
    # zoom -- rare, and it must not be served a differently-bounded payload.
    if date_from is None and date_to is None:
        cached = cache_mod.read(f"history:{isin.strip().upper()}")
        if cached is not None:
            # Deals land intraday; the cached chart was built last night. Joined
            # fresh here so a cached payload never hides this morning's block deal.
            from momentum import deals as deals_mod

            out = dict(cached)
            since = dt.date.fromisoformat(out["from"]) if out.get("from") else None
            if not out.get("symbol"):
                # Payloads cached before the symbol fix carry null; the deals lookup
                # and the live quote are both keyed by ticker.
                meta = loader.security_meta(isin.strip().upper()) or {}
                out["symbol"] = meta.get("symbol")
            out["deals"] = deals_mod.for_symbol(out.get("symbol"), since)
            return out
    try:
        return history_mod.build(isin.strip().upper(), date_from, date_to)
    except NotVerified as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except NoData as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/whats-new")
def whats_new(trade_date: dt.date | None = None) -> dict:
    """New entries, drops and time-on-list versus the PREVIOUS scan.

    The shortlist says what qualifies today; this says what is new today. Without
    the distinction every morning looks like eleven fresh ideas, and re-reading the
    same eight names as if they were new is how a scanner becomes noise.
    """
    cached = cache_mod.read("whats-new")
    if cached is not None:
        return cached
    from momentum import churn

    return churn.whats_new(trade_date)


@router.get("/flows")
def flows() -> dict:
    """Sectoral liquidity: FPI net investment per sector, plus market-wide DII/FPI.

    Sits between the shortlist and the regime strip in the UI because that is what it
    is for: the shortlist's sector column is computed from price, and this is the
    independent check on whether money actually moved that way.

    Two facts the payload carries explicitly, because both are easy to misread:
    the FPI sector series is FORTNIGHTLY (so `period_label` must be shown), and DII
    is MARKET-WIDE with no sector attribution available anywhere in the source.
    """
    cached = cache_mod.read("flows")
    if cached is not None:
        return cached
    from momentum import flows as flows_mod

    try:
        return flows_mod.sector_liquidity()
    except Exception as exc:  # noqa: BLE001
        # A missing or churning nsdl_fpi output must not take down the dashboard.
        log.warning("flows_unavailable", error=repr(exc))
        return {
            "available": False,
            "sectors": [],
            "market": None,
            "error": f"{type(exc).__name__}: {exc}",
            "hint": "run: momentum load-flows",
        }


@router.get("/flows/{sector}")
def flow_history(sector: str, periods: int = Query(60, ge=4, le=200)) -> dict:
    """Fortnightly FPI net-flow history for one broad sector, for the drill-down chart."""
    from momentum import flows as flows_mod

    try:
        return flows_mod.sector_history(sector, periods)
    except Exception as exc:  # noqa: BLE001
        log.warning("flow_history_failed", sector=sector, error=repr(exc))
        raise HTTPException(status_code=404, detail=f"no flow history for {sector!r}") from exc


@router.get("/trending-sectors")
def trending_sectors(
    trade_date: dt.date | None = None,
    level: str = Query("broad", pattern="^(broad|sector|industry|basic)$"),
) -> dict:
    """Per-sector realised price change over 1D / 1W / 1M, with the adv/dec split.

    The fast counterpart to /api/sectors. That route reports sector_rank, a 126-day
    median RS that deliberately skips the last five sessions, so it cannot say what a
    sector did this week. This one can, and the two disagreeing is informative rather
    than a bug -- see momentum/trending.py.

    Equal-weighted medians over the gated universe, NOT a cap-weighted sector index.
    `basis` says so in the payload because the panel looks like an index board.

    `level` selects the granularity: broad (12 macro sectors, the labels the rest of
    the dashboard uses) through basic (184 basic industries, the granularity a
    published trending-sectors board shows). One level per response and one cache row
    each -- all four together is ~120 KB to render the 12 rows the page opens with.
    """
    if trade_date is None:
        cached = cache_mod.read(f"trending-sectors:{level}")
        if cached is not None:
            return cached
    from momentum import trending

    try:
        return trending.sector_trends(trade_date, level)
    except Exception as exc:  # noqa: BLE001
        # Same posture as /api/flows: a sector panel outage must not take the
        # dashboard down, and available=False is a state the UI already renders.
        log.warning("trending_sectors_failed", error=repr(exc))
        return {
            "available": False,
            "reason": f"{type(exc).__name__}: {exc}",
            "level": level,
            "rows": [],
        }


@router.get("/recent")
def recent(
    days: int = Query(10, ge=2, le=60),
    upto: dt.date | None = None,
    view: str = Query("full", pattern="^(full|summary)$"),
) -> dict:
    """The trailing N trading sessions of shortlists, plus per-name repeat counts.

    Two weeks of history in one payload, because the question "what does this
    scanner keep telling me" cannot be answered from today's screen.

    Sessions with no successful scan are RETURNED with scanned=false rather than
    skipped: appearance counts are out of the sessions that actually ran, and
    compressing the window would make a missed run look like an absence of signal.
    """
    # `view=summary` drops the two big lists -- the session grid and every name in
    # the window -- and keeps the repeats, the counts and the coverage line. Measured:
    # the full payload is 75 KB against 22 KB for /api/scan at limit=200, and the
    # dashboard's strip renders from `repeats` alone. Serving the grid to draw eight
    # chips made the cheap panel on the page the most expensive request on it.
    #
    # Computed by SUBTRACTION from the full payload rather than by a second query, so
    # the summary can never disagree with the page it links to.
    summary = view == "summary"

    # Only the DEFAULT window is cached. A custom days/upto is a deliberate query and
    # can pay live cost, exactly as /api/scan treats an explicit trade_date.
    if days == 10 and upto is None:
        cached = cache_mod.read("recent:summary" if summary else "recent")
        if cached is not None:
            return cached
    from momentum import recent as recent_mod

    out = recent_mod.recent(days, upto)
    if summary:
        out = {k: v for k, v in out.items() if k not in ("sessions", "names")}
        # Named, so a consumer cannot mistake the absence of `sessions` for a window
        # in which nothing was scanned.
        out["view"] = "summary"
        out["omitted"] = ["sessions", "names"]
    return out


@router.get("/factors")
def factors(trade_date: dt.date | None = None) -> dict:
    """Every gated name's style factor exposures on one date, for the Factors screen."""
    if trade_date is None:
        cached = cache_mod.read("factors")
        if cached is not None:
            return cached
    return factors_mod.universe(trade_date)


@router.get("/factors/tilt")
def factor_tilt() -> dict:
    """The official shortlist's average factor exposure, today and over 60 sessions."""
    cached = cache_mod.read("factors:tilt")
    if cached is not None:
        return cached
    return factors_mod.tilt()


@router.get("/news/board")
def news_board() -> dict:
    """The shortlist with each name's GDELT news volume and sentiment.

    Live, never cached: the feed updates hourly and the daily cache would freeze it.
    One indexed aggregate over a few thousand rows.
    """
    return news_mod.board()


@router.get("/news/{isin}")
def news(isin: str, days: int = Query(7, ge=1, le=30),
         bin_minutes: int = Query(30, ge=15, le=1440)) -> dict:
    """One name's news: intraday bins, 90 days of daily counts, headlines."""
    return news_mod.for_isin(isin.strip().upper(), days=days, bin_minutes=bin_minutes)


@router.get("/sectors")
def sectors(trade_date: dt.date | None = None) -> dict:
    """Sector ranking for the scanned date, for the dashboard's sector strip."""
    cached = cache_mod.read("sectors")
    if cached is not None:
        return cached
    row = _latest_scan_row(trade_date)
    if row is None:
        return {"as_of": None, "scan_available": False, "sectors": []}
    d = row["trade_date"]
    rows = fetch_all(
        """
        SELECT sector, min(sector_rank) AS sector_rank,
               max(sector_median_rs) AS median_rs, count(*) AS candidates
          FROM momentum.candidate
         WHERE trade_date = %s AND sector IS NOT NULL
         GROUP BY sector ORDER BY sector_rank NULLS LAST
        """,
        (d,),
    )
    return {
        "as_of": d.isoformat(),
        "scan_available": True,
        "sectors": [dict(r) for r in rows],
        # Stated explicitly: sectors come from an external file, not the pipeline.
        "source": "momentum.sector_map (external classification)",
    }


# ------------------------------------------------------------------ live (Kite)
# Display only: the EOD scan, the signals and every indicator are untouched by these.
# See momentum/live.py for the auth flow and why the token is shared with Strategy_3.
@router.get("/live/status")
def live_status() -> dict:
    from momentum import live

    return live.status()


@router.get("/live/quotes")
def live_quotes(symbols: str = Query(..., max_length=20000)) -> dict:
    from momentum import live

    try:
        return live.quotes(symbols.split(","))
    except live.KiteError as exc:
        # 503, not 500: "no token today" is a state the UI explains, not a crash.
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/live/scan")
def live_scan() -> dict:
    """The newest intraday re-scan (momentum.live_scan): PROVISIONAL, on today's
    forming bar. The official shortlist is /api/scan. Never cached: it changes every
    ~15 minutes, and one indexed row is cheap."""
    from momentum import intraday, live

    market = live.market_state()
    try:
        r = intraday.latest()
    except Exception as exc:  # noqa: BLE001 -- table absent (local DB before 012)
        return {"available": False, "market": market, "reason": f"live scan not set up: {exc}"}
    if not r:
        return {"available": False, "market": market, "reason": "no live scan has run yet"}
    today = dt.datetime.now(live.IST).date()
    # Every stored run of that session, oldest first: the list's path through the day.
    timeline = [
        {
            "run_id": x["run_id"],
            "at": x["run_at"].astimezone(live.IST).strftime("%H:%M"),
            "status": x["status"],
            "n": x["n"],
            "added": x["added"],
            "dropped": x["dropped"],
            "error": (x["error"] or "")[:200] or None,
        }
        for x in intraday.day_summary(r["session_date"])["rows"]
    ]
    return {
        "available": True,
        "current": r["session_date"] == today,
        "timeline": timeline,
        "run_id": r["run_id"],
        "run_at": r["run_at"].astimezone(live.IST).isoformat(timespec="seconds"),
        "session_date": r["session_date"].isoformat(),
        "base_date": r["base_date"].isoformat(),
        "market": market,
        "quoted": r["quoted"],
        "unquoted": r["unquoted"],
        "held_out": len(r["held_out"] or []),
        "regime_state": (r["regime"] or {}).get("state"),
        "candidates": r["candidates"],
        "added": r["added"],
        "dropped": r["dropped"],
        "compared_to": r["compared_to"],
    }


@router.get("/macro")
def macro_board() -> dict:
    """NIFTY, SENSEX, USD/INR, gold, S&P 500 and Brent from Kite -- the last two are
    labelled proxies. See momentum/macro.py for what each tile actually is."""
    from momentum import live, macro

    try:
        return macro.snapshot()
    except live.KiteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/macro/intraday")
def macro_intraday() -> dict:
    from momentum import live, macro

    try:
        return macro.intraday()
    except live.KiteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/arbitrage")
def arbitrage(
    hurdle: float | None = Query(None, ge=0, le=0.5, description="annual hurdle, 0.065 = 6.5%"),
    cost_cc: float | None = Query(None, ge=0, le=0.05, description="C&C round-trip cost, fraction"),
    cost_cal: float | None = Query(None, ge=0, le=0.05, description="calendar round-trip cost, fraction"),
) -> dict:
    """Cash-and-carry and calendar spreads over every NSE future, live from Kite.
    One quote sweep is shared by all viewers for 10s. The cost and hurdle parameters
    only change the arithmetic on top of it, so a slider never refetches from Kite.
    See momentum/arbitrage.py."""
    from momentum import arbitrage as arb_mod
    from momentum import live

    try:
        return arb_mod.snapshot(
            hurdle=arb_mod.DEFAULT_HURDLE if hurdle is None else hurdle,
            cost_cc=arb_mod.DEFAULT_COST_CC if cost_cc is None else cost_cc,
            cost_cal=arb_mod.DEFAULT_COST_CAL if cost_cal is None else cost_cal,
        )
    except live.KiteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


class KiteSessionIn(BaseModel):
    request_token: str


@router.get("/options/board")
def options_board() -> dict:
    """The options cross-section: the latest stored sweep over every F&O underlying
    (IV and its percentile, expected move, skew, PCR, max pain, OI build-up, event
    flag), tagged with shortlist membership. Stored, not live: see `momentum options`."""
    from momentum import options as opt_mod

    return opt_mod.board()


@router.get("/options/hedge")
def options_hedge(index: str = Query("NIFTY", max_length=20)) -> dict:
    """The cost of an index put under the official shortlist, beta-weighted."""
    from momentum import options as opt_mod

    return opt_mod.hedge(index=index.upper())


@router.get("/options/{name}")
def options_chain(name: str) -> dict:
    """One underlying's full chain now, live from Kite: near and next expiry, every
    strike with IV, delta, OI and OI change against the last stored session. The
    name is an F&O underlying (RELIANCE, NIFTY), a tracker symbol or an ISIN.
    One fetch serves every viewer for 15 s."""
    from momentum import live
    from momentum import options as opt_mod

    resolved = opt_mod.resolve_name(name, get_settings())
    if not resolved:
        raise HTTPException(status_code=404, detail=f"{name} has no listed NSE options")
    try:
        return opt_mod.live_chain(resolved)
    except live.KiteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/live/session")
def live_session(body: KiteSessionIn) -> dict:
    from momentum import live

    try:
        return live.create_session(body.request_token)
    except live.KiteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

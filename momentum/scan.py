"""The scan. Gate -> features -> RS -> sectors -> regime -> signals -> sizing -> store.

ORDER MATTERS AND IS NOT ARBITRARY
----------------------------------
1. Gate first, so nothing unverified or illiquid ever enters a computation.
2. Features on the gated set only -- computing indicators for 4,065 ISINs to then
   discard 2,500 of them wastes most of the runtime.
3. RS percentiles across the FULL gated set, before the RS cut. The percentile is
   only meaningful relative to everything that could have been ranked.
4. Regime from the full gated set too: breadth means "% of the tradeable universe
   above its 200DMA", not "% of the shortlist", which would be circular.
5. Signals only on the strong-RS subset -- the spec's rule that timing signals fire
   inside the strong-RS set, not across the whole market.
6. Sizing last, because it needs the regime multiplier.

A CANDIDATE NEEDS A TIMING TRIGGER, NOT JUST A SIGNAL
-----------------------------------------------------
Strong RS makes a name eligible; a firing TIMING cell makes it a candidate. The
distinction is load-bearing. ts_momentum is a context cell -- "90-day return
positive" -- which nearly every strong-RS name passes, so when any firing signal
qualified a candidate the shortlist came out at 261 names, i.e. the whole strong-RS
set. See registry.TIMING_SIGNALS.

signal_hit still records every signal's non-firing REASON for each candidate, so
/api/snapshot can explain a near-miss rather than just omitting the cell.
"""

from __future__ import annotations

import datetime as dt
import uuid

import structlog

from app.config import Settings, get_settings

from . import conviction as conv
from . import features as F
from . import loader, regime as regime_mod, selection, sizing, store
from .signals import registry

log = structlog.get_logger(__name__)


def run(
    trade_date: dt.date | None = None,
    settings: Settings | None = None,
    persist: bool = True,
    overlay=None,
) -> dict:
    """`overlay(bars, bench) -> (as_of, bars, bench)` appends a forming session to the
    loaded bars before anything is computed -- the intraday re-scan (intraday.py)
    uses it to add today's Kite bar. Everything downstream is the same code path."""
    s = settings or get_settings()
    run_uid = uuid.uuid4().hex[:16]

    d = trade_date or loader.latest_trade_date(s)
    if d is None:
        raise RuntimeError("mkt.eod is empty; nothing to scan")

    log.info("scan_start", trade_date=str(d), run_uid=run_uid)

    # ---------------------------------------------------------------- 1. the gate
    gated = loader.gated_universe(d, s)
    if gated.height == 0:
        raise RuntimeError(f"no securities passed the gate on {d}")

    isins = gated["isin"].to_list()
    meta_by_isin = {r["isin"]: r for r in gated.to_dicts()}

    # -------------------------------------------------------------- 2. bar window
    depth = F.bars_required(s)
    days = loader.trading_days(d, depth, s)
    since = days[0] if days else d
    bars = loader.load_bars(isins, since, d, s)
    bench = loader.load_benchmark(since, d, s)
    if overlay is not None:
        d, bars, bench = overlay(bars, bench)
    frames = F.split_and_compute(bars, s)
    log.info(
        "features_built",
        gated=gated.height,
        with_history=len(frames),
        dropped_short_history=gated.height - len(frames),
        bars=bars.height,
    )

    # ------------------------------------------------------- 3. RS + percentiles
    scores = selection.add_percentiles(selection.rs_scores(frames, s))
    strong = set(selection.strong_rs(scores, s))

    # ---------------------------------------------------------------- 4. sectors
    smap = loader.load_sector_map(s)
    sector_of: dict[str, str | None] = {}
    if smap.height > 0:
        lookup = {r["isin"]: r["broad_sector"] for r in smap.to_dicts()}
        sector_of = {i: lookup.get(i) for i in frames}
    else:
        sector_of = {i: None for i in frames}
    sec_ranks, sec_medians, sec_order = selection.sector_ranking(scores, sector_of, s)
    leading = selection.top_sectors(sec_order)

    # ----------------------------------------------------------------- 5. regime
    rg = regime_mod.evaluate(d, bench, frames, s)
    log.info("regime", state=rg.state, breadth=rg.breadth_pct, reason=rg.reason)

    # ---------------------------------------------- 6. signals on the strong set
    candidates: list[dict] = []
    signal_rows: list[dict] = []

    for isin in strong:
        f = frames[isin]
        last = F.latest_row(f)
        results = registry.evaluate_all(f, s)
        fired = registry.fired_names(results)

        for name, res in results.items():
            signal_rows.append(
                {
                    "isin": isin,
                    "signal_name": name,
                    "fired": bool(res["fired"]),
                    "entry_ref": res["entry_ref"],
                    "stop": res["stop"],
                    "one_r": res["one_r"],
                    "meta": res["meta"],
                }
            )

        # Needs a real TRIGGER, not just context. ts_momentum fires on most of the
        # strong-RS set, so "any signal" produced a 261-name "shortlist".
        if not registry.is_candidate(fired):
            continue

        sc = scores[isin]
        gm = meta_by_isin[isin]
        ext = selection.extension_atr(last["close"], last["sma20"], last["atr14"])

        # When several cells fire, take the TIGHTEST stop (highest stop price). It is
        # the most conservative risk statement, and using the widest would silently
        # size up on the very names with the most confirmation.
        #
        # Only TIMING cells contribute a stop: ts_momentum carries the standard ATR
        # scaffold so the shared path can handle it uniformly, but it is not the
        # reason for the trade, so its stop must not define the risk.
        timing = registry.timing_fired(fired)
        firing = [results[n] for n in timing if results[n]["stop"] is not None]
        chosen = max(firing, key=lambda r: r["stop"]) if firing else results[timing[0]]

        size = sizing.size_position(
            chosen["entry_ref"], chosen["stop"], chosen["one_r"], rg.risk_multiplier, s
        )

        sec = sector_of.get(isin)
        cv = conv.compute(
            n_signals=len(fired),
            rs_pctile=sc.get("rs_pctile"),
            dist_52w_high=sc.get("dist_52w_high"),
            extension_atr=ext,
            pead_flag=False,          # no earnings feed; see conviction module
            settings=s,
        )

        vol_vs_med = None
        if last.get("volume") is not None and last.get("vol_med20"):
            if last["vol_med20"] > 0:
                vol_vs_med = last["volume"] / last["vol_med20"]

        candidates.append(
            {
                "isin": isin,
                "symbol": gm["symbol"],
                "series_flag": gm["series_flag"],
                "quality_status": gm["quality_status"],
                "sector": sec,
                "sector_rank": sec_ranks.get(sec) if sec else None,
                "sector_median_rs": sec_medians.get(sec) if sec else None,
                "leading_sector": bool(sec and sec in leading),
                "close": last["close"],
                "rs_score": sc.get("rs_score"),
                "rs_pctile": sc.get("rs_pctile"),
                "high52": sc.get("high52"),
                "dist_52w_high": sc.get("dist_52w_high"),
                "atr14": last["atr14"],
                "adv_20": gm["adv_20"],
                "extension_atr": ext,
                "vol_vs_median": vol_vs_med,
                "sma20": last["sma20"],
                "sma100": last["sma100"],
                "sma200": last["sma200"],
                "rsi14": last["rsi14"],
                "rsi2": last["rsi2"],
                "adx14": last["adx14"],
                "chandelier": last["chandelier"],
                "signals": fired,
                "trader_sheet": registry.is_trader_sheet(fired),
                "entry_ref": size.entry_ref,
                "stop": size.stop,
                "one_r": size.one_r,
                "shares": size.shares,
                "position_value": size.position_value,
                "pct_book": size.pct_book,
                "risk_amount": size.risk_amount,
                "conviction": cv.score,
                "breach_flags": size.breach_flags,
            }
        )

    # ------------------------------------------------------- 7. rank, caps, store
    candidates.sort(
        key=lambda c: (
            -(c["conviction"] or 0.0),
            -(c["rs_pctile"] or 0.0),
            -(c["adv_20"] or 0.0),
        )
    )
    for i, c in enumerate(candidates, start=1):
        c["rank"] = i
    sizing.apply_sector_cap(candidates, s)

    # signal_hit is kept only for names that became candidates: rows for the ~200
    # strong-RS names that fired nothing are noise, and they are recomputable.
    cand_isins = {c["isin"] for c in candidates}
    signal_rows = [r for r in signal_rows if r["isin"] in cand_isins]

    counts = {
        "universe_rows": gated.height,
        "gated_rows": len(frames),
        "strong_rs_rows": len(strong),
    }
    notes = None
    if smap.height == 0:
        notes = "sector map not loaded; sector momentum and sector cap inactive"

    if persist:
        store.write_scan(
            d, run_uid, rg.to_api(), counts, candidates, signal_rows, notes, s
        )

    log.info(
        "scan_done",
        trade_date=str(d),
        gated=gated.height,
        strong_rs=len(strong),
        candidates=len(candidates),
        regime=rg.state,
    )

    return {
        "trade_date": d,
        "run_uid": run_uid,
        "regime": rg,
        "counts": counts,
        "candidates": candidates,
        "signal_rows": signal_rows,
        "sector_order": sec_order,
        "sector_medians": sec_medians,
        "notes": notes,
    }

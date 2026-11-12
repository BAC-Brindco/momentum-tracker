"""Per-ISIN snapshot, computed on demand.

Cheap enough not to cache: one security, ~330 bars, all indicators, ~15ms. Caching
it would mean a second staleness surface to reason about for no gain.

VERIFICATION IS RE-CHECKED HERE, NOT ASSUMED
--------------------------------------------
A snapshot can be requested for any ISIN by URL, including one that never appeared
in a scan. So this module re-runs the gate rather than trusting that the caller only
asks about candidates: an unverified name must not be chartable just because someone
typed its ISIN. `verified` in the response is the result of an actual check against
mkt.security_quality, not a constant.
"""

from __future__ import annotations

import datetime as dt

from app.config import Settings, get_settings
from app.db import fetch_one

from . import conviction as conv
from . import features as F
from . import factors as factors_mod
from . import loader, selection, sizing
from . import options as options_mod
from .signals import registry


class NotVerified(Exception):
    """Raised for an ISIN that is not security_quality.status = 'verified'."""


class NoData(Exception):
    """Raised for an ISIN with no bars, or too few to compute indicators."""


def quality_status(isin: str, settings: Settings | None = None) -> str | None:
    row = fetch_one(
        "SELECT status FROM mkt.security_quality WHERE isin = %s",
        (isin,),
        settings=settings,
    )
    return row["status"] if row else None


def _current_regime(trade_date: dt.date, settings: Settings | None = None) -> dict:
    """The stored regime for the date. Falls back to neutral if no scan exists.

    Neutral, not risk_on: sizing must never default to full risk because the scan
    has not been run.
    """
    row = fetch_one(
        """
        SELECT regime_state, risk_multiplier, breadth_pct, index_vs_200dma,
               index_rising, vix, vix_pctile, vix_status, benchmark_symbol
          FROM momentum.scan_run
         WHERE trade_date <= %s AND status = 'success'
         ORDER BY trade_date DESC LIMIT 1
        """,
        (trade_date,),
        settings=settings,
    )
    if row is None:
        return {
            "state": "neutral",
            "risk_multiplier": 0.5,
            "note": "no scan on record; regime defaulted to neutral",
        }
    return {
        "state": row["regime_state"],
        "risk_multiplier": row["risk_multiplier"],
        "breadth_pct": row["breadth_pct"],
        "index_vs_200dma": row["index_vs_200dma"],
        "index_rising": row["index_rising"],
        "vix": row["vix"],
        "vix_pctile": row["vix_pctile"],
        "vix_status": row["vix_status"],
        "benchmark": row["benchmark_symbol"],
    }


def build(
    isin: str, trade_date: dt.date | None = None, settings: Settings | None = None
) -> dict:
    s = settings or get_settings()

    status = quality_status(isin, s)
    if status != "verified":
        raise NotVerified(
            f"{isin} has security_quality.status={status!r}; only 'verified' "
            "securities are served"
        )

    d = trade_date or loader.latest_trade_date(s)
    if d is None:
        raise NoData("mkt.eod is empty")

    depth = F.bars_required(s)
    days = loader.trading_days(d, depth, s)
    since = days[0] if days else d
    bars = loader.load_bars([isin], since, d, s)
    if bars.height == 0:
        raise NoData(f"no bars for {isin} between {since} and {d}")
    if bars.height < s.min_history_bars:
        raise NoData(
            f"{isin} has {bars.height} bars; {s.min_history_bars} required for a "
            "52-week high and a 200-day average"
        )

    f = F.compute_features(bars.sort("trade_date"), s)
    last = F.latest_row(f)

    meta = loader.security_meta(isin, s) or {}
    results = registry.evaluate_all(f, s)
    fired = registry.fired_names(results)

    # RS percentile is only meaningful against the whole gated set, so it is read
    # from the stored scan rather than recomputed for one name in isolation.
    stored = fetch_one(
        """
        SELECT rank, rs_score, rs_pctile, sector, sector_rank, sector_median_rs,
               conviction, trader_sheet, breach_flags
          FROM momentum.candidate WHERE trade_date = %s AND isin = %s
        """,
        (d, isin),
        settings=s,
    )

    rvol = last.get("rvol126")
    ret126 = None
    from . import indicators as ind

    ret126 = ind.pct_change_skip(f["close"], s.rs_lookback, s.rs_skip).to_list()[-1]
    rs_score = (ret126 / rvol) if (ret126 is not None and rvol) else None

    high52 = last.get("high52")
    dist = (last["close"] / high52 - 1.0) if (high52 and last.get("close")) else None
    ext = selection.extension_atr(last.get("close"), last.get("sma20"), last.get("atr14"))

    vol_vs_med = None
    if last.get("volume") is not None and last.get("vol_med20"):
        if last["vol_med20"] > 0:
            vol_vs_med = last["volume"] / last["vol_med20"]

    rg = _current_regime(d, s)

    timing = registry.timing_fired(fired)
    if timing:
        firing = [results[n] for n in timing if results[n]["stop"] is not None]
        chosen = max(firing, key=lambda r: r["stop"]) if firing else results[timing[0]]
    else:
        # Not a candidate today. Still show what a 2-ATR stop WOULD imply, clearly
        # labelled hypothetical, so the sizing block is never blank.
        atr = last.get("atr14")
        close = last.get("close")
        if atr and close:
            stop = close - s.atr_stop_mult * atr
            chosen = {"entry_ref": close, "stop": stop, "one_r": close - stop}
        else:
            chosen = {"entry_ref": None, "stop": None, "one_r": None}

    size = sizing.size_position(
        chosen["entry_ref"], chosen["stop"], chosen["one_r"],
        rg.get("risk_multiplier") or 0.0, s,
    )

    opt_block = options_mod.for_symbol(meta.get("symbol") or last.get("symbol"), s)

    cv = conv.compute(
        n_signals=len(fired),
        rs_pctile=stored["rs_pctile"] if stored else None,
        dist_52w_high=dist,
        extension_atr=ext,
        pead_flag=False,
        settings=s,
    )

    return {
        "isin": isin,
        "symbol": meta.get("symbol") or last.get("symbol"),
        "name": meta.get("name"),
        "as_of": d.isoformat(),
        "verified": True,
        "quality_status": status,
        "sector": stored["sector"] if stored else _sector_of(isin, s),
        "sector_rank": stored["sector_rank"] if stored else None,
        "sector_median_rs": stored["sector_median_rs"] if stored else None,
        "in_scan": stored is not None,
        "rank": stored["rank"] if stored else None,
        "rs_score": rs_score,
        "rs_pctile": stored["rs_pctile"] if stored else None,
        "ret_126d_skip5": ret126,
        "realized_vol_126d": rvol,
        "close": last.get("close"),
        "high52": high52,
        "dist_52w_high": dist,
        "atr": last.get("atr14"),
        "atr_pct_of_price": (last["atr14"] / last["close"])
        if (last.get("atr14") and last.get("close"))
        else None,
        "adv": _adv(isin, d, s),
        "extension_atr": ext,
        "vol_vs_median": vol_vs_med,
        "rsi14": last.get("rsi14"),
        "rsi2": last.get("rsi2"),
        "adx14": last.get("adx14"),
        "sma20": last.get("sma20"),
        "sma100": last.get("sma100"),
        "sma200": last.get("sma200"),
        "chandelier": last.get("chandelier"),
        "regime": rg,
        "sizing": {
            **size.to_api(),
            "hypothetical": not timing,
            "basis": chosen.get("meta", {}).get("stop_basis")
            if isinstance(chosen, dict) and chosen.get("meta")
            else None,
        },
        "conviction": cv.to_api(),
        "signals": fired,
        "timing_signals": timing,
        "trader_sheet": registry.is_trader_sheet(fired),
        "signals_detail": [
            {
                "name": name,
                "label": registry.LABELS[name],
                "timing": name in registry.TIMING_SIGNALS,
                "fired": res["fired"],
                "entry_ref": res["entry_ref"],
                "stop": res["stop"],
                "one_r": res["one_r"],
                "meta": res["meta"],
            }
            for name, res in results.items()
        ],
        # TODO(earnings): no earnings/results feed exists in this DB. AGM/EGM rows in
        # silver.corp_action_event are MEETING dates, not results dates, so serving
        # them here would be fabrication. See config.earnings_table.
        "earnings": None,
        # Style factor exposures vs the gated universe, with peer averages. Read from
        # the stored factor run (momentum.factor_exposure), like rs_pctile above:
        # a z-score is only meaningful against the whole cross-section. None when the
        # name is outside the gated universe or the factor job has not run.
        "factors": factors_mod.for_isin(isin, d, s),
        # Options context: the latest stored chain summary for this name (None when it
        # has no listed options or the sweep has not run), and the trade's stop held
        # against the option market's one-day and to-expiry sigma. The live chain is
        # fetched by the page itself from /api/options/{symbol}.
        "options": opt_block,
        "stop_vs_move": options_mod.stop_vs_move(
            (chosen["entry_ref"] - chosen["stop"]) / chosen["entry_ref"]
            if (chosen.get("entry_ref") and chosen.get("stop")) else None,
            opt_block,
        ),
    }


def _sector_of(isin: str, settings: Settings | None = None) -> str | None:
    row = fetch_one(
        "SELECT broad_sector FROM momentum.sector_map WHERE isin = %s",
        (isin,),
        settings=settings,
    )
    return row["broad_sector"] if row else None


def _adv(isin: str, d: dt.date, settings: Settings | None = None) -> float | None:
    row = fetch_one(
        "SELECT adv_20 FROM mkt.eod WHERE isin = %s AND trade_date = %s "
        "ORDER BY in_universe DESC LIMIT 1",
        (isin, d),
        settings=settings,
    )
    return row["adv_20"] if row else None

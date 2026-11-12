"""The chart payload. Everything Lightweight Charts needs, shaped so the browser
only draws.

WHY THE BACKEND SHAPES THIS
---------------------------
Indicators are computed here, never in the browser, so the chart and the shortlist
can never disagree. If the frontend recomputed SMA200, the number in the metrics
panel and the line on the chart would drift apart the moment either implementation
changed -- and the one that matters (the one the signal used) is this one.

LIGHTWEIGHT CHARTS DATA RULES THIS SATISFIES
--------------------------------------------
* Every series is sorted ascending by time and has no duplicate times, or v5 throws.
* Overlay series omit points entirely where the indicator is null; they do NOT emit
  {time, value: null}. A null value renders as a gap in v5 but is rejected outright
  by some series types, and omitting is unambiguous.
* `time` is a 'yyyy-mm-dd' business-day string. Bar dates are already IST trading
  dates from NSE, so there is no timezone conversion to do -- converting would risk
  shifting a date across a boundary and misaligning a marker by one session.

ADJUSTED PRICES
---------------
o_adj/h_adj/l_adj/c_adj, so history is continuous across splits and bonuses. A chart
drawn on raw prices shows a 1:10 split as a 90% crash, and every overlay computed
from it is wrong on both sides of the event.
"""

from __future__ import annotations

import datetime as dt
import math

import structlog

from app.config import Settings, get_settings

from . import features as F
from . import indicators as ind
from . import loader
from .signals import registry
from .snapshot import NoData, NotVerified, quality_status

log = structlog.get_logger(__name__)

# Institutional palette. Navy is the house accent; the rest are chosen so the three
# moving averages stay distinguishable in greyscale print as well as on screen.
# Faster than the scan's 20-day average, for timing an entry on the chart. Off by
# default: with SMA 20 and 200 already drawn, five lines on by default is clutter.
FAST_SMAS = (5, 10)

COLORS = {
    "sma5": "#7A4FA3",
    "sma10": "#2E7FA3",
    "sma20": "#1F3864",
    "sma100": "#C08A2E",
    "sma200": "#8C1D18",
    "donch_hi": "#5B8C5A",
    "donch_lo": "#5B8C5A",
    "donch20_lo": "#9AA5B1",
    "macd": "#1F3864",
    "macd_signal": "#C08A2E",
    "macd_hist_up": "#14664A",
    "macd_hist_down": "#A32B22",
    "entry": "#1F3864",
    "stop": "#A32B22",
    "high52": "#C08A2E",
    # S/R zones. Deliberately cooler and lower-contrast than entry/stop: those two are
    # decisions with a number behind them, these are observations about where price has
    # turned before. The chart should not make them shout louder than the trade.
    "sr_support": "#4C8C7B",
    "sr_resistance": "#9C6B7A",
    # Option open-interest levels (momentum/options.py): the put wall below, the call
    # wall above, max pain between. Same register as S/R -- observations, not decisions.
    "oi_put_wall": "#4C8C7B",
    "oi_call_wall": "#9C6B7A",
    "max_pain": "#8A94A6",
    "cone": "#9C7A3E",
    "iv": "#7A4FA3",
    "rv": "#5B6B7C",
    # Futures OI build-up quadrants (markers under the bars and the OI-change pane).
    "bu_long_buildup": "#14664A",
    "bu_short_buildup": "#A32B22",
    "bu_short_covering": "#C08A2E",
    "bu_long_unwinding": "#8A94A6",
    "event": "#C08A2E",
    # Trendlines and pattern outlines. Cooler and thinner than the trade geometry:
    # entry and stop are decisions, these are drawings over history.
    "trend_support": "#3E7F9C",
    "trend_resistance": "#9C7A3E",
    "pattern": "#7E6BA8",
    "pattern_confirmed": "#35C48D",
    "pattern_invalidated": "#8A94A6",
    "up": "#14664A",
    "down": "#A32B22",
    # A spike session: volume at chart_volume_spike_mult x its trailing 20-day median.
    "vol_spike": "#E8A93B",
    "vol_median": "#9AA5B1",
}


def _line(f, col: str) -> list[dict]:
    """A {time, value} series with nulls OMITTED (see module docstring)."""
    dates = f["trade_date"].to_list()
    vals = f[col].to_list()
    return [
        {"time": d.isoformat(), "value": float(v)}
        for d, v in zip(dates, vals)
        if v is not None
    ]


def build(
    isin: str,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    settings: Settings | None = None,
) -> dict:
    s = settings or get_settings()

    status = quality_status(isin, s)
    if status != "verified":
        raise NotVerified(
            f"{isin} has security_quality.status={status!r}; only 'verified' "
            "securities are charted"
        )

    latest = loader.latest_trade_date(s)
    if latest is None:
        raise NoData("mkt.eod is empty")
    upto = min(date_to, latest) if date_to else latest

    # Indicators need warm-up bars BEFORE the requested window, or SMA200 would be
    # null for the first 200 visible bars. So we load extra history and only trim the
    # visible range at the end.
    warmup = F.bars_required(s)
    if date_from:
        days = loader.trading_days(date_from, warmup, s)
        load_since = days[0] if days else date_from
    else:
        days = loader.trading_days(upto, warmup + 500, s)
        load_since = days[0] if days else upto

    bars = loader.load_bars([isin], load_since, upto, s)
    if bars.height == 0:
        raise NoData(f"no bars for {isin} between {load_since} and {upto}")

    f = F.compute_features(bars.sort("trade_date"), s)
    # Fast averages for the chart only. Not scan features: nothing fires on them, so
    # they are added here rather than to every name the scan computes.
    f = f.with_columns(
        *(ind.sma(f["close"], n).alias(f"sma{n}") for n in FAST_SMAS)
    )
    last = F.latest_row(f)

    # Signals evaluated on the FULL frame (so lookbacks are intact), then the frame is
    # trimmed for display.
    results = registry.evaluate_all(f, s)
    fired = registry.fired_names(results)
    timing = registry.timing_fired(fired)

    visible = f.filter(f["trade_date"] >= date_from) if date_from else f

    dates = visible["trade_date"].to_list()
    o, h, l, c = (visible[k].to_list() for k in ("open", "high", "low", "close"))
    v = visible["volume"].to_list()

    # Delivery % and turnover per session, for the volume tooltip. Fetched here rather
    # than added to loader.load_bars, because load_bars feeds the scan and the scan has
    # no use for either -- widening its frame would change a golden-tested path for a
    # hover label.
    extras = loader.volume_extras(isin, dates[0], dates[-1], s) if dates else {}
    med20 = visible["vol_med20"].to_list() if "vol_med20" in visible.columns else [None] * len(dates)

    bars_out: list[dict] = []
    volume_out: list[dict] = []
    spikes = 0
    for i, d in enumerate(dates):
        if c[i] is None:
            continue
        t = d.isoformat()
        bars_out.append(
            {
                "time": t,
                "open": float(o[i]) if o[i] is not None else float(c[i]),
                "high": float(h[i]) if h[i] is not None else float(c[i]),
                "low": float(l[i]) if l[i] is not None else float(c[i]),
                "close": float(c[i]),
            }
        )
        if v[i] is not None:
            prev = c[i - 1] if i > 0 else None
            rising = prev is not None and c[i] >= prev
            ratio = (float(v[i]) / med20[i]) if med20[i] else None
            # SPIKE = a session at spike_mult x its own trailing 20-day median. Against
            # the trailing median, not the window's, so "unusual" means unusual for
            # that stretch of the name's life rather than for the whole chart.
            spike = ratio is not None and ratio >= s.chart_volume_spike_mult
            if spike:
                spikes += 1
            ex = extras.get(d) or {}
            volume_out.append(
                {
                    "time": t,
                    "value": float(v[i]),
                    "color": COLORS["vol_spike"] if spike
                    else COLORS["up"] if rising else COLORS["down"],
                    "dir": "up" if rising else "down",
                    "spike": spike,
                    "ratio": round(ratio, 2) if ratio is not None else None,
                    "chg_pct": (
                        round(100.0 * (c[i] - prev) / prev, 2) if prev else None
                    ),
                    "deliv_pct": ex.get("deliv_pct"),
                    "turnover": ex.get("turnover"),
                    "turnover_is_nse": ex.get("turnover_is_nse", False),
                }
            )

    # ----------------------------------------------------- trendlines & patterns
    # Computed on the VISIBLE window, not the full warm-up frame, so every point a
    # shape returns is inside the chart's own data range and can actually be drawn.
    # A pattern whose left edge sits 400 bars before the first visible bar would be a
    # line into nowhere.
    from . import patterns as patterns_mod

    try:
        shapes = patterns_mod.detect(
            visible["trade_date"].to_list(),
            visible["high"].to_list(),
            visible["low"].to_list(),
            visible["close"].to_list(),
            visible["volume"].to_list(),
            last.get("atr14"),
            last.get("vol_med20"),
            s,
        )
    except Exception as exc:  # noqa: BLE001
        # Geometry is the least important thing on this chart. It must never be the
        # reason the chart fails to render.
        log.warning("patterns_failed", isin=isin, error=repr(exc))
        shapes = {"available": False, "reason": f"{type(exc).__name__}: {exc}",
                  "trendlines": [], "patterns": []}

    # -------------------------------------------------------------- volume scale
    # NO CAP, NO CLIPPING. The pane used to clamp its scale at 5x the median and draw
    # everything above it at the same height, which made the median readable but made
    # every busy day identical -- a 6x day and a 60x day were the same amber stub, and
    # telling them apart is exactly what the pane is for on the days that matter.
    #
    # Every bar is now sent at its true value. The frontend draws the pane on a
    # compressed (square-root by default) scale, which keeps an ordinary session
    # visible next to a 100x spike AND keeps the ordering and the gaps between the
    # spikes. The raw numbers are what the tooltip prints.
    vols = [pt["value"] for pt in volume_out]
    vol_median = sorted(vols)[len(vols) // 2] if vols else None

    # ---------------------------------------------------------------- price lines
    price_lines: list[dict] = []
    entry = stop = None
    if timing:
        firing = [results[n] for n in timing if results[n]["stop"] is not None]
        chosen = max(firing, key=lambda r: r["stop"]) if firing else results[timing[0]]
        entry, stop = chosen["entry_ref"], chosen["stop"]
    elif last.get("close") is not None and last.get("atr14"):
        # Hypothetical, so the chart still shows the risk geometry for a name that is
        # not a candidate today. Labelled so it cannot be read as a live level.
        entry = last["close"]
        stop = entry - s.atr_stop_mult * last["atr14"]

    if entry is not None:
        price_lines.append(
            {"price": round(entry, 2), "title": "Entry (next open)",
             "color": COLORS["entry"], "lineStyle": 0}
        )
    if stop is not None:
        price_lines.append(
            {"price": round(stop, 2), "title": "Stop", "color": COLORS["stop"],
             "lineStyle": 2}
        )
    if last.get("high52") is not None:
        price_lines.append(
            {"price": round(last["high52"], 2), "title": "52w high",
             "color": COLORS["high52"], "lineStyle": 2}
        )

    # ------------------------------------------------------- support / resistance
    # Computed on the FULL frame, like the signals, so the lookback is intact even
    # when the visible window is short. See momentum/levels.py for the method and for
    # why nothing is ever marked at this week's high.
    #
    # Drawn at the zone MID as a single dotted line rather than as a shaded band: six
    # bands across a candle chart obscures the thing being read, and the zone's width
    # is carried in the payload and printed in the table beneath instead. Marked `sr`
    # so the frontend can hide them without the backend deciding they are optional.
    from . import levels as levels_mod

    sr = levels_mod.zones(
        f["trade_date"].to_list(),
        f["high"].to_list(),
        f["low"].to_list(),
        last.get("close"),
        last.get("atr14"),
        s,
    )
    for z in sr.get("zones", []):
        support = z["kind"] == "support"
        price_lines.append(
            {
                "price": z["mid"],
                # Terse: the axis already shows the price, so the label only has to
                # say which side it is and how many turns formed it.
                "title": f"{'S' if support else 'R'} x{z['touches']}",
                "color": COLORS["sr_support" if support else "sr_resistance"],
                "lineStyle": 2,
                "sr": True,
                # Which zone this line is, so the table under the chart can show and
                # hide them one at a time rather than all together.
                "srId": z["id"],
            }
        )

    # -------------------------------------------------------------------- markers
    markers: list[dict] = []
    if bars_out:
        last_time = bars_out[-1]["time"]
        for name in timing:
            markers.append(
                {
                    "time": last_time,
                    "position": "belowBar",
                    "shape": "arrowUp",
                    "color": COLORS["up"],
                    "text": registry.LABELS[name],
                }
            )

    # Corporate-action marks: the chart is on ADJUSTED prices, so a split shows no
    # jump -- which is correct but hides that anything happened. These marks put the
    # event back on the chart without distorting the series.
    visible_from = dates[0] if dates else load_since
    visible_times = {b["time"] for b in bars_out}
    for ca in loader.corp_action_marks(isin, visible_from, upto, s):
        t = ca["ex_date"].isoformat()
        if t not in visible_times:
            continue  # a marker on a date with no bar would make v5 throw
        markers.append(
            {
                "time": t,
                "position": "aboveBar",
                "shape": "circle",
                "color": COLORS["sma100"],
                "text": ca.get("label") or _ca_label(ca),
            }
        )

    # The exchange's corporate-action history for this name, including events that
    # are announced but not yet ex -- the table under the chart. From the NSE pipeline
    # when its tables exist; empty (and said so) when they do not.
    from . import pipeline as pipeline_mod

    corp_actions = pipeline_mod.corporate_actions(isin, visible_from, None, s)
    deliv_20 = pipeline_mod.delivery_avg(isin, upto, 20, s)

    # v5 requires markers sorted by time.
    markers.sort(key=lambda m: m["time"])

    # Bulk and block deals in the visible window. Drawn by the frontend in the VOLUME
    # pane, directly above the bars, because a deal explains a volume bar. See
    # momentum/deals.py -- a feed failure returns available=False, never an error.
    from . import deals as deals_mod

    # The feature frame carries no symbol column, so this payload's "symbol" was
    # always null -- harmless while nothing keyed on it, fatal for the deals lookup
    # and the live quote, which are both keyed by NSE ticker.
    symbol = last.get("symbol")
    if not symbol:
        try:
            symbol = (loader.security_meta(isin, s) or {}).get("symbol")
        except Exception as exc:  # noqa: BLE001
            log.warning("symbol_lookup_failed", isin=isin, error=repr(exc))

    deals = deals_mod.for_symbol(symbol, dates[0] if dates else None, s)

    # ---------------------------------------------------------------- options
    # The option chain's history for the window (momentum/options.py chart_block):
    # stepped wall overlays, the expected-move cone, build-up markers under the bars,
    # event markers above them, an IV pane against realised vol, and a futures-OI
    # change pane. All from the stored sweep; none of it is a scan input.
    from . import options as options_mod

    anchor = (dates[-1], bars_out[-1]["close"]) if (dates and bars_out) else None
    opt = options_mod.chart_block(symbol, dates[0] if dates else None, upto, anchor, s)
    opt_overlays: dict[str, list[dict]] = {}
    opt_panes: dict[str, list[dict]] = {}
    opt_series: list[dict] = []
    if opt["available"]:
        sess = [x for x in opt["sessions"] if x["time"] in visible_times]
        for key, field in (("put_wall", "put_wall"), ("call_wall", "call_wall"), ("max_pain", "max_pain")):
            opt_overlays[key] = [{"time": x["time"], "value": float(x[field])} for x in sess if x[field]]
        if opt["cone"]:
            opt_overlays["cone_hi"] = opt["cone"]["hi"]
            opt_overlays["cone_lo"] = opt["cone"]["lo"]
        opt_panes["iv"] = [{"time": x["time"], "value": round(100 * x["atm_iv"], 2)}
                           for x in sess if x["atm_iv"] and x["iv_quality"] == "ok"]
        # Realised vol, 20 sessions, annualised, in the same units as the IV line, so
        # the pane answers "is the market charging more than this name has delivered".
        closes_all = f["close"].to_list()
        dates_all = f["trade_date"].to_list()
        rv: list[dict] = []
        for i in range(20, len(closes_all)):
            win = [closes_all[j] for j in range(i - 20, i + 1)]
            if any(x is None or x <= 0 for x in win):
                continue
            rets = [math.log(win[j] / win[j - 1]) for j in range(1, len(win))]
            mu = sum(rets) / len(rets)
            var = sum((r - mu) ** 2 for r in rets) / (len(rets) - 1)
            t = dates_all[i].isoformat()
            if t in visible_times:
                rv.append({"time": t, "value": round(100 * math.sqrt(var * 252), 2)})
        opt_panes["rv20"] = rv
        opt_panes["fut_oi_chg"] = [
            {"time": x["time"], "value": round(100 * x["fut_oi_chg_pct"], 2),
             "color": COLORS.get(f"bu_{x['buildup']}", COLORS["max_pain"])}
            for x in sess if x["fut_oi_chg_pct"] is not None
        ]
        for x in sess:
            if x["buildup"] in ("long_buildup", "short_buildup", "short_covering", "long_unwinding"):
                markers.append({
                    "time": x["time"], "position": "belowBar", "shape": "circle",
                    "color": COLORS[f"bu_{x['buildup']}"], "text": "", "size": 0.6,
                })
        for ev in opt["events"]:
            if ev["time"] in visible_times:
                markers.append({
                    "time": ev["time"], "position": "aboveBar", "shape": "square",
                    "color": COLORS["event"],
                    "text": f"event ±{100 * ev['move_pct']:.1f}%" if ev["move_pct"] else "event",
                })
        markers.sort(key=lambda m: m["time"])
        opt_series = [
            {"key": "walls", "label": "OI walls & max pain", "group": "overlay", "default": True},
            {"key": "cone", "label": "Expected-move cone", "group": "overlay", "default": True},
            {"key": "iv", "label": "Implied vs realised vol", "group": "pane", "default": True},
            {"key": "fut_oi", "label": "Futures OI change", "group": "pane", "default": False},
        ]

    price = last.get("close") or 1.0
    return {
        "isin": isin,
        "symbol": symbol,
        "from": bars_out[0]["time"] if bars_out else None,
        "to": bars_out[-1]["time"] if bars_out else None,
        "bars": bars_out,
        "volume": volume_out,
        "overlays": {
            **{f"sma{n}": _line(visible, f"sma{n}") for n in FAST_SMAS},
            "sma20": _line(visible, "sma20"),
            "sma100": _line(visible, "sma100"),
            "sma200": _line(visible, "sma200"),
            "donch55_hi": _line(visible, "donch55_hi"),
            "donch55_lo": _line(visible, "donch55_lo"),
            "donch20_lo": _line(visible, "donch20_lo"),
            **opt_overlays,
        },
        "panes": {
            # The 20-session rolling median of volume, drawn over the histogram. This
            # is what makes the pane readable as RELATIVE volume: "taller than the
            # line" is a judgement anyone can make at a glance, where "12.4M" requires
            # remembering what normal looks like for this name.
            #
            # It is the SAME vol_med20 that feeds vol_vs_median on the shortlist, not a
            # second average computed for the chart, so the line and the column can
            # never disagree.
            "volume_med": _line(visible, "vol_med20"),
            "rsi14": _line(visible, "rsi14"),
            "adx14": _line(visible, "adx14"),
            "macd": _line(visible, "macd"),
            "macd_signal": _line(visible, "macd_signal"),
            # Histogram is coloured per bar rather than by series, so the sign is
            # readable without reading the axis.
            "macd_hist": [
                {
                    "time": p["time"],
                    "value": p["value"],
                    "color": COLORS["macd_hist_up"] if p["value"] >= 0
                    else COLORS["macd_hist_down"],
                }
                for p in _line(visible, "macd_hist")
            ],
            **opt_panes,
        },
        # What the frontend is allowed to toggle, and where each thing belongs.
        # Declared by the backend so a new indicator appears in the UI's toggle list
        # without a frontend change, and so the two cannot disagree about which pane
        # something lives in.
        #
        # THE DEFAULTS ARE A DELIBERATELY SHORT LIST.
        # This opened with five overlays, six S/R lines, entry, stop, 52w high and
        # three indicator panes all at once, and the reasonable complaint was that it
        # looked cluttered -- it was. What survives by default is the minimum that
        # answers "is this trending and is it breaking out": a fast and a slow average,
        # the S/R zones, volume and RSI.
        #
        # SMA 100, both Donchian bands and MACD are one click away and nothing is
        # removed. A default is a claim about what most people need most of the time,
        # not a claim about what is useful.
        "series": [
            *({"key": f"sma{n}", "label": f"SMA {n}", "group": "overlay", "default": False}
              for n in FAST_SMAS),
            {"key": "sma20", "label": "SMA 20", "group": "overlay", "default": True},
            {"key": "sma100", "label": "SMA 100", "group": "overlay", "default": False},
            {"key": "sma200", "label": "SMA 200", "group": "overlay", "default": True},
            {"key": "donch55_hi", "label": "Donchian 55 hi", "group": "overlay", "default": False},
            {"key": "donch55_lo", "label": "Donchian 55 lo", "group": "overlay", "default": False},
            {"key": "donch20_lo", "label": "Donchian 20 lo", "group": "overlay", "default": False},
            {"key": "sr", "label": "S/R zones", "group": "overlay", "default": True},
            {"key": "trendlines", "label": "Trendlines", "group": "overlay", "default": False},
            {"key": "patterns", "label": "Patterns", "group": "overlay", "default": True},
            {"key": "volume", "label": "Volume", "group": "pane", "default": True},
            {"key": "rsi14", "label": "RSI 14", "group": "pane", "default": True},
            {"key": "adx14", "label": "ADX 14", "group": "pane", "default": False},
            {"key": "macd", "label": "MACD 12/26/9", "group": "pane", "default": False},
            *opt_series,
        ],
        "priceLines": price_lines,
        # The zones in full -- bounds, touch counts, the dated pivots that formed each
        # one -- so the table under the chart can show what the line is standing for.
        # A line at 597 says nothing about whether it is two touches from July or
        # seven from across the year.
        "levels": sr,
        # Trendlines and chart patterns, each with its drawable points, its breakout
        # state, the volume behind that break and the textbook measured target.
        "shapes": shapes,
        "markers": markers,
        "deals": deals,
        "options": opt,
        "corporate_actions": {
            "available": pipeline_mod.has("silver.corp_action_event", s),
            "events": corp_actions,
        },
        "colors": COLORS,
        "meta": {
            # 2 decimals for most Indian equities; 1 tick is Rs 0.01 above Rs 1.
            "pricescale": 100,
            "minMove": 0.01 if price >= 1 else 0.0001,
            "verified": True,
            "adjusted": True,
            "timezone": "Asia/Kolkata",
            # Volume pane scaling. See the block that computes these.
            "volume_median": vol_median,
            "volume_max": max(vols) if vols else None,
            "volume_spikes": spikes,
            "volume_spike_mult": s.chart_volume_spike_mult,
            "deliv_pct_20d": deliv_20,
            "rsi_guides": [30, 70],
            "adx_guides": [25],
            "macd_params": [s.macd_fast, s.macd_slow, s.macd_signal],
            "signals_fired": fired,
            "timing_fired": timing,
        },
    }


def _ca_label(ca: dict) -> str:
    t = (ca.get("type") or "CA").replace("_", " ").title()
    num, den = ca.get("ratio_num"), ca.get("ratio_den")
    if num and den:
        return f"{t} {int(num)}:{int(den)}"
    if ca.get("div_amount"):
        return f"{t}"
    return t

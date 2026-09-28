"""Trendlines, chart patterns, and breakout state — geometry, not prophecy.

WHAT THIS DOES
--------------
Finds, from confirmed swing pivots:

  * TRENDLINES   sloping support and resistance fitted through two or more pivots
  * PATTERNS     double top / double bottom, head and shoulders and its inverse,
                 rectangle, ascending / descending / symmetrical triangle, flag,
                 pennant
  * BREAKOUTS    whether price has closed beyond a pattern's boundary, whether volume
                 confirmed it, and the measured target that follows from the shape

and returns each as drawable points plus the numbers behind it.

WHAT IT DOES NOT DO, SAID PLAINLY
---------------------------------
It does not predict. Every pattern here is a geometric description of bars that have
already closed. The literature these definitions come from is not evidence that the
shapes work, and nothing in this repo backtests them -- the same caveat that governs
the five timing cells and the support/resistance zones governs this.

Pattern recognition is also the part of technical analysis most prone to finding faces
in clouds. Loosen the tolerances and every chart contains every pattern; tighten them
and none does. So the tolerances are named settings, each detector states the exact
inequalities it requires, and every returned pattern carries the dated pivots it was
built from. If a pattern looks wrong on the chart, the pivots say why.

MEASURED TARGETS ARE ARITHMETIC, NOT FORECASTS
----------------------------------------------
`target` is the textbook measured move: the pattern's height projected from the
breakout. It is reported because it is the convention and because it is checkable --
NOT because this app has any evidence price reaches it. Treated as a forecast it would
be exactly the false precision the rest of this codebase refuses.

NO LOOKAHEAD, INHERITED
-----------------------
Every pattern is built on levels.swing_pivots, which cannot emit a pivot in the last
`sr_pivot_span` sessions because those bars are not yet confirmed. A pattern therefore
cannot form on the strength of a bar that has not settled, and one cannot appear today
and vanish tomorrow. Breakout DETECTION deliberately uses the closes after the final
pivot, which is sound: those bars have closed, and the article's own rule is a close
beyond the boundary.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import structlog

from app.config import Settings, get_settings

from .levels import swing_pivots

log = structlog.get_logger(__name__)


# ============================================================== small helpers
def _line_at(x1: int, y1: float, x2: int, y2: float, x: int) -> float:
    """Value of the line through two points, at x. Vertical pairs never occur:
    callers only build lines between pivots at different indices."""
    if x2 == x1:
        return y1
    return y1 + (y2 - y1) * (x - x1) / (x2 - x1)


def _slope_pct_per_bar(x1: int, y1: float, x2: int, y2: float) -> float:
    """Slope as % of the starting price per bar, so it is comparable across names."""
    if x2 == x1 or y1 == 0:
        return 0.0
    return 100.0 * ((y2 - y1) / (x2 - x1)) / y1


def _fmt(d: dt.date) -> str:
    return d.isoformat()


# ================================================================ trendlines
def trendlines(
    dates: list[dt.date],
    highs: list[float | None],
    lows: list[float | None],
    closes: list[float | None],
    hi_idx: list[int],
    lo_idx: list[int],
    tol: float,
    settings: Settings | None = None,
) -> list[dict[str, Any]]:
    """Sloping support and resistance lines fitted through swing pivots.

    A candidate line is drawn through every pair of same-type pivots far enough apart.
    It survives only if price RESPECTED it between its endpoints: for a resistance
    line, no close may exceed it by more than the tolerance, because a line price has
    already cut through is not a line anyone is trading against. That single validity
    rule is what separates a trendline from any two points joined up, and it is why
    this returns a handful of lines rather than hundreds.

    Scored by touches first -- a third pivot on the same line is the whole reason
    trendlines are interesting -- then by how much of the window they span.
    """
    s = settings or get_settings()
    out: list[dict[str, Any]] = []
    n = len(dates)
    if n < 2:
        return out

    for kind, idxs, prices in (
        ("resistance", hi_idx, highs),
        ("support", lo_idx, lows),
    ):
        cands: list[dict[str, Any]] = []
        for a in range(len(idxs)):
            for b in range(a + 1, len(idxs)):
                i, j = idxs[a], idxs[b]
                if j - i < s.trend_min_span:
                    continue
                yi, yj = prices[i], prices[j]
                if yi is None or yj is None:
                    continue

                # Validity: price must not have closed decisively through the line
                # between its endpoints.
                broken = False
                for k in range(i, j + 1):
                    c = closes[k]
                    if c is None:
                        continue
                    lv = _line_at(i, yi, j, yj, k)
                    if kind == "resistance" and c > lv + tol:
                        broken = True
                        break
                    if kind == "support" and c < lv - tol:
                        broken = True
                        break
                if broken:
                    continue

                # Touches: other pivots of the same type sitting on the line.
                touches = 0
                touch_pts = []
                for t in idxs:
                    if t < i or t > j:
                        continue
                    p = prices[t]
                    if p is None:
                        continue
                    if abs(p - _line_at(i, yi, j, yj, t)) <= tol:
                        touches += 1
                        touch_pts.append(t)
                if touches < s.trend_min_touches:
                    continue

                cands.append(
                    {
                        "kind": kind,
                        "i": i,
                        "j": j,
                        "y1": yi,
                        "y2": yj,
                        "touches": touches,
                        "touch_idx": touch_pts,
                        "span": j - i,
                        "score": touches * 100 + (j - i),
                    }
                )

        cands.sort(key=lambda c: c["score"], reverse=True)

        # Keep the strongest, dropping near-duplicates. Two lines through mostly the
        # same pivots are one line drawn twice, and on a chart they read as a band that
        # is not there.
        kept: list[dict[str, Any]] = []
        for c in cands:
            if any(
                len(set(c["touch_idx"]) & set(k["touch_idx"])) >= 2 for k in kept
            ):
                continue
            kept.append(c)
            if len(kept) >= s.trend_max_lines:
                break

        last = n - 1
        for c in kept:
            # Relevance gate, same reasoning as the S/R distance cap: a trendline
            # projecting to 235 while price is 635 is a true fact about last winter
            # and a line into empty space on today's chart. Measured in ATRs so it
            # means the same thing across names.
            _y = _line_at(c["i"], c["y1"], c["j"], c["y2"], last)
            _c = closes[last]
            if _c is not None and s.trend_max_dist_atr and tol > 0:
                atr_est = tol / s.pattern_tol_atr if s.pattern_tol_atr else None
                if atr_est and abs(_y - _c) > s.trend_max_dist_atr * atr_est:
                    continue
            # Extended to the last bar, because a trendline's use is where it sits
            # NOW. The segment through the pivots is marked separately so the drawn
            # line distinguishes observed from projected.
            y_end = _line_at(c["i"], c["y1"], c["j"], c["y2"], last)
            c_last = closes[last]
            slope = _slope_pct_per_bar(c["i"], c["y1"], c["j"], c["y2"])
            out.append(
                {
                    "kind": c["kind"],
                    "touches": c["touches"],
                    "from": _fmt(dates[c["i"]]),
                    "to": _fmt(dates[c["j"]]),
                    "span_sessions": c["span"],
                    "slope_pct_per_bar": round(slope, 4),
                    "direction": (
                        "rising" if slope > 0.01 else "falling" if slope < -0.01
                        else "flat"
                    ),
                    # Two points is all Lightweight Charts needs to draw a straight
                    # line, and sending two instead of N keeps the payload honest
                    # about what a trendline is.
                    "points": [
                        {"time": _fmt(dates[c["i"]]), "value": round(c["y1"], 2)},
                        {"time": _fmt(dates[last]), "value": round(y_end, 2)},
                    ],
                    "value_now": round(y_end, 2),
                    "dist_pct": (
                        round(100.0 * (y_end - c_last) / c_last, 2)
                        if c_last else None
                    ),
                    "pivots": [
                        {"date": _fmt(dates[t]), "price": round(prices[t], 2)}
                        for t in c["touch_idx"]
                    ],
                    # The article's rule: a close beyond the trendline, with volume.
                    "broken": bool(
                        c_last is not None
                        and (
                            (c["kind"] == "resistance" and c_last > y_end + tol)
                            or (c["kind"] == "support" and c_last < y_end - tol)
                        )
                    ),
                }
            )
    return out


# ================================================================== patterns
def _vol_confirm(
    vols: list[float | None], idx: int, med: float | None, mult: float
) -> dict[str, Any]:
    """Did volume confirm the break at `idx`?

    The article is unambiguous that volume is what separates a breakout from a
    fakeout, and equally clear that low volume is a warning rather than a veto. So
    this reports the ratio and a verdict; it never suppresses a pattern.
    """
    v = vols[idx] if 0 <= idx < len(vols) else None
    if v is None or not med:
        return {"volume_ratio": None, "volume_confirms": None}
    ratio = v / med
    return {
        "volume_ratio": round(ratio, 2),
        "volume_confirms": bool(ratio >= mult),
    }


def _resolve(
    closes: list[float | None],
    vols: list[float | None],
    start: int,
    trigger: float,
    invalidation: float,
    bias_down: bool,
    tol: float,
    med_vol: float | None,
    s: Settings,
) -> dict[str, Any]:
    """Resolve a DIRECTIONAL pattern: confirmed, invalidated, failed, or still forming.

    WHY A SEPARATE RESOLVER FROM THE RANGE ONE
    A double top is a claim that price breaks DOWN through the neckline. The first
    version of this module tested both boundaries symmetrically, so a double top whose
    price later broke UP through the highs came back labelled "broken_up" -- which is
    not a double top resolving, it is a double top being wrong. Every name in the
    sample carried a double top, a double bottom and a head and shoulders, all
    "broken_up" at once, which is the faces-in-clouds failure this module is supposed
    to avoid rather than exhibit.

    So a reversal shape has two levels with different meanings:
        trigger       break it in the bias direction and the pattern is CONFIRMED
        invalidation  break it the other way and the pattern is INVALIDATED

    Whichever is hit first decides, because that is the order the trader would have
    experienced them. `failed` is reserved for its real meaning: confirmed, then closed
    back through the trigger inside `pattern_fakeout_bars` -- the fakeout the article
    names as the main risk.
    """
    n = len(closes)
    for k in range(start, n):
        c = closes[k]
        if c is None:
            continue
        confirmed = (c < trigger - tol) if bias_down else (c > trigger + tol)
        invalid = (c > invalidation + tol) if bias_down else (c < invalidation - tol)

        if invalid:
            return {
                "state": "invalidated",
                "direction": "up" if bias_down else "down",
                "break_index": k,
                "bars_since_break": n - 1 - k,
                **_vol_confirm(vols, k, med_vol, s.pattern_volume_mult),
                "closed_back_inside": False,
                "resolved_index": k,
            }
        if confirmed:
            after = [
                closes[m] for m in range(k + 1, min(n, k + 1 + s.pattern_fakeout_bars))
            ]
            back = any(
                m is not None and ((m > trigger + tol) if bias_down else (m < trigger - tol))
                for m in after
            )
            return {
                "state": "failed" if back else "confirmed",
                "direction": "down" if bias_down else "up",
                "break_index": k,
                "bars_since_break": n - 1 - k,
                **_vol_confirm(vols, k, med_vol, s.pattern_volume_mult),
                "closed_back_inside": back,
                "resolved_index": k,
            }
    return {
        "state": "forming",
        "direction": None,
        "break_index": None,
        "bars_since_break": None,
        "volume_ratio": None,
        "volume_confirms": None,
        "closed_back_inside": False,
        "resolved_index": None,
    }


def _breakout_state(
    closes: list[float | None],
    vols: list[float | None],
    start: int,
    upper: float,
    lower: float,
    tol: float,
    med_vol: float | None,
    s: Settings,
) -> dict[str, Any]:
    """Has price left a NEUTRAL pattern, which way, on what volume, and did it hold?

    Only for shapes with no directional thesis -- the rectangle and the symmetrical
    triangle -- where the break itself is the signal and its direction is the
    information. Every shape that carries a bias (both reversals, both directional
    triangles, flags and pennants) uses _resolve instead, because for those a break
    the wrong way refutes the shape rather than fulfilling it.

    `start` is the bar after the pattern's last pivot -- everything from there on has
    closed, so this reads history rather than peeking.

    A break that closes back inside within `pattern_fakeout_bars` is reported as
    `failed`. The article calls that a fakeout and names it the main risk of trading
    breakouts; a detector that only ever reported successful breaks would be
    describing a different market from the one being traded.
    """
    n = len(closes)
    for k in range(start, n):
        c = closes[k]
        if c is None:
            continue
        up = c > upper + tol
        down = c < lower - tol
        if not (up or down):
            continue

        after = [closes[m] for m in range(k + 1, min(n, k + 1 + s.pattern_fakeout_bars))]
        back_inside = any(
            m is not None and (lower - tol) <= m <= (upper + tol) for m in after
        )
        return {
            # A range pattern has no wrong way to break -- the break IS the signal, and
            # which way it went is the information. Only a close back inside is a
            # failure. Same vocabulary as _resolve so the UI has one set of states.
            "state": "failed" if back_inside else "confirmed",
            "direction": "up" if up else "down",
            "break_index": k,
            "bars_since_break": n - 1 - k,
            **_vol_confirm(vols, k, med_vol, s.pattern_volume_mult),
            "closed_back_inside": back_inside,
            "resolved_index": k,
        }
    return {
        "state": "forming",
        "direction": None,
        "break_index": None,
        "bars_since_break": None,
        "volume_ratio": None,
        "volume_confirms": None,
        "closed_back_inside": False,
        "resolved_index": None,
    }


def _resolve_lines(
    closes: list[float | None],
    vols: list[float | None],
    start: int,
    upper,
    lower,
    bias: str,
    tol: float,
    med_vol: float | None,
    s: Settings,
) -> dict[str, Any]:
    """Resolve a two-boundary shape whose boundaries SLOPE.

    The fixed-level resolvers above test a close against one number. A wedge or a
    channel moves: its upper line at the break is not its upper line today, and the
    earlier version measured every break against the boundary's value at the LAST bar
    -- so a triangle that broke out two months ago was judged against where its lines
    had converged to since. Here each close is tested against the lines at its own bar.

    Neutral shapes (rectangle, symmetrical triangle, channels, broadening) have no
    wrong way to break. A directional one is confirmed by the break its bias implies
    and invalidated by the other.
    """
    n = len(closes)
    for k in range(start, n):
        c = closes[k]
        if c is None:
            continue
        uk, lk = upper(k), lower(k)
        up, down = c > uk + tol, c < lk - tol
        if not (up or down):
            continue
        direction = "up" if up else "down"
        after = [closes[m] for m in range(k + 1, min(n, k + 1 + s.pattern_fakeout_bars))]
        if bias == "neutral":
            back = any(
                m is not None and lower(k) - tol <= m <= upper(k) + tol for m in after
            )
            state = "failed" if back else "confirmed"
        else:
            wanted = "up" if bias == "bullish" else "down"
            if direction != wanted:
                state, back = "invalidated", False
            else:
                back = any(
                    m is not None and ((m < uk - tol) if up else (m > lk + tol))
                    for m in after
                )
                state = "failed" if back else "confirmed"
        return {
            "state": state,
            "direction": direction,
            "break_index": k,
            "bars_since_break": n - 1 - k,
            **_vol_confirm(vols, k, med_vol, s.pattern_volume_mult),
            "closed_back_inside": back,
            "resolved_index": k,
        }
    return {
        "state": "forming",
        "direction": None,
        "break_index": None,
        "bars_since_break": None,
        "volume_ratio": None,
        "volume_confirms": None,
        "closed_back_inside": False,
        "resolved_index": None,
    }


def _shape(
    name: str,
    label: str,
    direction: str,
    dates: list[dt.date],
    pts: list[tuple[int, float]],
    extra: dict[str, Any],
) -> dict[str, Any]:
    return {
        "name": name,
        "label": label,
        # The bias the textbook assigns the shape once it breaks the expected way.
        # A description of the convention, not a prediction of this instance.
        "bias": direction,
        "from": _fmt(dates[pts[0][0]]),
        "to": _fmt(dates[pts[-1][0]]),
        "points": [
            {"time": _fmt(dates[i]), "value": round(v, 2)} for i, v in pts
        ],
        **extra,
    }


def detect(
    dates: list[dt.date],
    highs: list[float | None],
    lows: list[float | None],
    closes: list[float | None],
    vols: list[float | None],
    atr: float | None,
    med_vol: float | None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Every trendline and pattern found in the window, newest data last."""
    s = settings or get_settings()

    if not dates or atr is None or atr <= 0:
        return {
            "available": False,
            "reason": "no ATR to scale the pattern tolerances by",
            "trendlines": [],
            "patterns": [],
        }

    look = min(len(dates), s.pattern_lookback)
    off = len(dates) - look
    d, h, lo, c, v = (
        dates[off:], highs[off:], lows[off:], closes[off:], vols[off:]
    )
    n = len(d)

    span = s.sr_pivot_span
    hi_idx, lo_idx = swing_pivots(h, lo, span)
    tol = s.pattern_tol_atr * atr

    tls = trendlines(d, h, lo, c, hi_idx, lo_idx, tol, s)
    pats: list[dict[str, Any]] = []
    last_close = c[-1]

    def add(p: dict[str, Any]) -> None:
        pats.append(p)

    # ------------------------------------------------------- double top / bottom
    # Two pivots at the same level with a meaningful reaction between them. The
    # separation floor matters: two highs three sessions apart are one high with a
    # wobble in it, and calling that a double top would make the pattern meaningless.
    for kind, idxs, prices, opp_idxs, opp_prices in (
        ("double_top", hi_idx, h, lo_idx, lo),
        ("double_bottom", lo_idx, lo, hi_idx, h),
    ):
        top = kind == "double_top"
        for a in range(len(idxs)):
            for b in range(a + 1, len(idxs)):
                i, j = idxs[a], idxs[b]
                if not (s.pattern_min_sep <= j - i <= s.pattern_max_sep):
                    continue
                pi, pj = prices[i], prices[j]
                if pi is None or pj is None or abs(pi - pj) > tol:
                    continue
                # A higher high (for a top) between the two is not a double top: price
                # already went through the level it is supposed to have failed at.
                lvl = max(pi, pj) if top else min(pi, pj)
                if top and any(h[x] is not None and h[x] > lvl + tol for x in range(i + 1, j)):
                    continue
                if not top and any(lo[x] is not None and lo[x] < lvl - tol for x in range(i + 1, j)):
                    continue
                between = [k for k in opp_idxs if i < k < j]
                if not between:
                    continue
                mid = (max if top else min)(
                    between, key=lambda k: opp_prices[k] if top else -opp_prices[k]
                )
                mid = (min if top else max)(
                    between, key=lambda k: opp_prices[k]
                )
                mv = opp_prices[mid]
                if mv is None:
                    continue
                height = abs((pi + pj) / 2 - mv)
                # The reaction between the two extremes has to be worth something, or
                # this is a flat range with two ticks in it.
                if height < s.pattern_min_height_atr * atr:
                    continue

                neckline = mv
                # Trigger is the neckline in the bias direction; invalidation is the
                # pair of extremes the other way. A double top that runs through its
                # own highs has been proved wrong, not resolved.
                st = _resolve(
                    c, v, j + 1,
                    trigger=neckline,
                    invalidation=max(pi, pj) if top else min(pi, pj),
                    bias_down=top, tol=tol, med_vol=med_vol, s=s,
                )
                target = (
                    neckline - height if top else neckline + height
                )
                add(_shape(
                    kind,
                    "Double top" if top else "Double bottom",
                    "bearish" if top else "bullish",
                    d,
                    [(i, pi), (mid, mv), (j, pj)],
                    {
                        "neckline": round(neckline, 2),
                        "height": round(height, 2),
                        "target": round(target, 2),
                        "target_basis": (
                            "height of the pattern projected from the neckline"
                        ),
                        **st,
                    },
                ))

    # ------------------------------------------- head and shoulders (and inverse)
    for kind, idxs, prices, opp_idxs, opp_prices in (
        ("head_and_shoulders", hi_idx, h, lo_idx, lo),
        ("inverse_head_and_shoulders", lo_idx, lo, hi_idx, h),
    ):
        top = kind == "head_and_shoulders"
        for a in range(len(idxs) - 2):
            i, k, j = idxs[a], idxs[a + 1], idxs[a + 2]
            pi, pk, pj = prices[i], prices[k], prices[j]
            if None in (pi, pk, pj):
                continue
            # Head clears both shoulders, shoulders roughly level with each other.
            if top:
                if not (pk > pi + tol and pk > pj + tol):
                    continue
            else:
                if not (pk < pi - tol and pk < pj - tol):
                    continue
            if abs(pi - pj) > s.pattern_shoulder_tol_atr * atr:
                continue
            t1 = [x for x in opp_idxs if i < x < k]
            t2 = [x for x in opp_idxs if k < x < j]
            if not t1 or not t2:
                continue
            n1 = (min if top else max)(t1, key=lambda x: opp_prices[x])
            n2 = (min if top else max)(t2, key=lambda x: opp_prices[x])
            if opp_prices[n1] is None or opp_prices[n2] is None:
                continue
            neck = (opp_prices[n1] + opp_prices[n2]) / 2
            height = abs(pk - neck)
            if height < s.pattern_min_height_atr * atr:
                continue
            # Neckline break confirms; a run through the head invalidates.
            st = _resolve(
                c, v, j + 1,
                trigger=neck, invalidation=pk,
                bias_down=top, tol=tol, med_vol=med_vol, s=s,
            )
            add(_shape(
                kind,
                "Head & shoulders" if top else "Inverse head & shoulders",
                "bearish" if top else "bullish",
                d,
                [(i, pi), (n1, opp_prices[n1]), (k, pk), (n2, opp_prices[n2]), (j, pj)],
                {
                    "neckline": round(neck, 2),
                    "height": round(height, 2),
                    "target": round(neck - height if top else neck + height, 2),
                    "target_basis": "head-to-neckline distance projected from the neckline",
                    **st,
                },
            ))

    # ------------------------------------------------------------ triple top / bottom
    # Three extremes at one level, each pair a real reaction apart. Preferred over the
    # doubles when both describe the same stretch -- a triple top is also two double
    # tops, and saying so would be counting one shape three times.
    for kind, idxs, prices, opp_idxs, opp_prices in (
        ("triple_top", hi_idx, h, lo_idx, lo),
        ("triple_bottom", lo_idx, lo, hi_idx, h),
    ):
        top = kind == "triple_top"
        for a in range(len(idxs) - 2):
            for b in range(a + 1, min(len(idxs) - 1, a + 1 + s.pattern_pair_reach)):
                for e in range(b + 1, min(len(idxs), b + 1 + s.pattern_pair_reach)):
                    i, k, j = idxs[a], idxs[b], idxs[e]
                    if k - i < s.pattern_min_sep or j - k < s.pattern_min_sep:
                        continue
                    if j - i > s.pattern_max_sep * 1.5:
                        continue
                    pi, pk, pj = prices[i], prices[k], prices[j]
                    if None in (pi, pk, pj):
                        continue
                    level = (pi + pk + pj) / 3
                    if max(abs(pi - level), abs(pk - level), abs(pj - level)) > tol:
                        continue
                    # Nothing in between may pierce the level. Skipping over a pivot
                    # that broke it is joining three points across a different shape.
                    if top and any(h[x] is not None and h[x] > level + tol for x in range(i + 1, j)):
                        continue
                    if not top and any(lo[x] is not None and lo[x] < level - tol for x in range(i + 1, j)):
                        continue
                    t1 = [x for x in opp_idxs if i < x < k and opp_prices[x] is not None]
                    t2 = [x for x in opp_idxs if k < x < j and opp_prices[x] is not None]
                    if not t1 or not t2:
                        continue
                    n1 = (min if top else max)(t1, key=lambda x: opp_prices[x])
                    n2 = (min if top else max)(t2, key=lambda x: opp_prices[x])
                    neck = (min if top else max)(opp_prices[n1], opp_prices[n2])
                    height = abs(level - neck)
                    if height < s.pattern_min_height_atr * atr:
                        continue
                    st = _resolve(
                        c, v, j + 1,
                        trigger=neck,
                        invalidation=max(pi, pk, pj) if top else min(pi, pk, pj),
                        bias_down=top, tol=tol, med_vol=med_vol, s=s,
                    )
                    add(_shape(
                        kind,
                        "Triple top" if top else "Triple bottom",
                        "bearish" if top else "bullish",
                        d,
                        [(i, pi), (n1, opp_prices[n1]), (k, pk), (n2, opp_prices[n2]),
                         (j, pj)],
                        {
                            "neckline": round(neck, 2),
                            "height": round(height, 2),
                            "target": round(neck - height if top else neck + height, 2),
                            "target_basis": "height of the pattern projected from the neckline",
                            **st,
                        },
                    ))

    # ------------------------------ two-boundary shapes: triangles, wedges, channels
    # Every shape bounded by a resistance line above and a support line below is the
    # same object with different slopes, so they are found together:
    #
    #     upper      lower      width        shape
    #     flat       flat       -            rectangle
    #     flat       rising     narrowing    ascending triangle
    #     falling    flat       narrowing    descending triangle
    #     falling    rising     narrowing    symmetrical triangle
    #     rising     rising     narrowing    rising wedge
    #     falling    falling    narrowing    falling wedge
    #     rising     rising     parallel     ascending channel
    #     falling    falling    parallel     descending channel
    #     rising     falling    widening     broadening formation
    #
    # "Flat" is measured in ATRs over the shape's own span, not in % per bar. The
    # previous version called a line flat only under 0.01% a bar, so over a 60-bar
    # range a boundary that drifted 1% was "sloping" -- and no rectangle, ascending or
    # descending triangle was ever found on a real chart. That was the bug.
    #
    # Each boundary is a line through two same-type pivots that price RESPECTED -- no
    # close beyond it by more than the tolerance anywhere across the shape -- which is
    # what separates a boundary from any two points joined up.
    def _bound_lines(idxs: list[int], prices: list) -> list[dict]:
        out_l = []
        for a in range(len(idxs)):
            for b in range(a + 1, min(len(idxs), a + 1 + s.pattern_pair_reach)):
                i, j = idxs[a], idxs[b]
                if j - i < s.pattern_min_sep:
                    continue
                if j - i > s.pattern_max_sep:
                    break
                yi, yj = prices[i], prices[j]
                if yi is None or yj is None:
                    continue
                touches = [
                    t for t in idxs
                    if i <= t <= j and prices[t] is not None
                    and abs(prices[t] - _line_at(i, yi, j, yj, t)) <= tol
                ]
                out_l.append({"i": i, "j": j, "yi": yi, "yj": yj, "touches": touches})
        return out_l

    resp_cache: dict[tuple, bool] = {}

    def _respects(tag: str, ln: dict, x0: int, x1: int, upper: bool) -> bool:
        key = (tag, ln["i"], ln["j"], x0, x1)
        if key in resp_cache:
            return resp_cache[key]
        ok = True
        for k in range(x0, x1 + 1):
            ck = c[k]
            if ck is None:
                continue
            y = _line_at(ln["i"], ln["yi"], ln["j"], ln["yj"], k)
            if (upper and ck > y + tol) or (not upper and ck < y - tol):
                ok = False
                break
        resp_cache[key] = ok
        return ok

    R = _bound_lines(hi_idx, h)
    Sp = _bound_lines(lo_idx, lo)
    flat_band = s.pattern_flat_atr * atr

    for r in R:
        for sp in Sp:
            lo_i, hi_i = max(r["i"], sp["i"]), min(r["j"], sp["j"])
            i0, i1 = min(r["i"], sp["i"]), max(r["j"], sp["j"])
            if hi_i - lo_i < s.pattern_min_overlap * (i1 - i0):
                continue
            if i1 - i0 < s.pattern_min_sep * 2:
                continue
            if len(r["touches"]) + len(sp["touches"]) < s.pattern_min_boundary_touches:
                continue

            def U(x: int, r=r) -> float:
                return _line_at(r["i"], r["yi"], r["j"], r["yj"], x)

            def L(x: int, sp=sp) -> float:
                return _line_at(sp["i"], sp["yi"], sp["j"], sp["yj"], x)

            w0, w1 = U(i0) - L(i0), U(i1) - L(i1)
            if w0 <= 0 or w1 <= 0:
                continue
            height = max(w0, w1)
            if height < s.pattern_min_height_atr * atr:
                continue
            du, dl = U(i1) - U(i0), L(i1) - L(i0)
            uf, lf = abs(du) <= flat_band, abs(dl) <= flat_band
            narrowing = w1 < w0 * (1 - s.pattern_converge_frac)
            widening = w1 > w0 * (1 + s.pattern_converge_frac)
            parallel = not narrowing and not widening

            if uf and lf:
                name, label, bias = "rectangle", "Rectangle", "neutral"
            elif uf and dl > 0 and narrowing:
                name, label, bias = "ascending_triangle", "Ascending triangle", "bullish"
            elif du < 0 and lf and narrowing:
                name, label, bias = "descending_triangle", "Descending triangle", "bearish"
            elif uf or lf:
                continue
            elif du < 0 < dl:
                name, label, bias = "symmetrical_triangle", "Symmetrical triangle", "neutral"
            elif du > 0 and dl > 0 and narrowing:
                name, label, bias = "rising_wedge", "Rising wedge", "bearish"
            elif du < 0 and dl < 0 and narrowing:
                name, label, bias = "falling_wedge", "Falling wedge", "bullish"
            elif du > 0 and dl > 0 and parallel:
                name, label, bias = "ascending_channel", "Ascending channel", "neutral"
            elif du < 0 and dl < 0 and parallel:
                name, label, bias = "descending_channel", "Descending channel", "neutral"
            elif du > 0 > dl and widening:
                name, label, bias = "broadening", "Broadening formation", "neutral"
            else:
                continue

            # Both boundaries must hold across the WHOLE shape, not just their own
            # stretch, or the overlap is two unrelated lines that happen to coexist.
            if not (_respects("r", r, i0, i1, True) and _respects("s", sp, i0, i1, False)):
                continue

            st = _resolve_lines(c, v, i1 + 1, U, L, bias, tol, med_vol, s)
            # Converging lines meet. Past the apex there is nothing left to break, so a
            # shape whose apex came before its resolution (or before today) is dropped.
            end = st["resolved_index"] if st["resolved_index"] is not None else n - 1
            if U(end) - L(end) <= 0:
                continue
            tgt = None
            if st["direction"] == "up":
                tgt = U(st["break_index"]) + (w1 if parallel else w0)
            elif st["direction"] == "down":
                tgt = L(st["break_index"]) - (w1 if parallel else w0)
            add(_shape(
                name, label, bias, d,
                [(i0, U(i0)), (end, U(end))],
                {
                    "upper": [
                        {"time": _fmt(d[i0]), "value": round(U(i0), 2)},
                        {"time": _fmt(d[end]), "value": round(U(end), 2)},
                    ],
                    "lower": [
                        {"time": _fmt(d[i0]), "value": round(L(i0), 2)},
                        {"time": _fmt(d[end]), "value": round(L(end), 2)},
                    ],
                    "touches": len(set(r["touches"])) + len(set(sp["touches"])),
                    "height": round(height, 2),
                    "target": round(tgt, 2) if tgt is not None else None,
                    "target_basis": (
                        "channel width projected from the break" if parallel
                        else "widest height of the pattern projected from the break"
                    ),
                    **st,
                },
            ))

    # ---------------------------------------------------------------- cup and handle
    # Two rims at roughly one level with a ROUNDED low between them, then a shallow
    # pullback (the handle) from the right rim. Rounded is tested, not assumed: a V
    # spends almost no time near its low, a cup spends a good share of it there.
    for a in range(len(hi_idx)):
        for b in range(a + 1, len(hi_idx)):
            i, j = hi_idx[a], hi_idx[b]
            span_ = j - i
            if span_ < s.cup_min_bars:
                continue
            if span_ > s.cup_max_bars:
                break
            ri, rj = h[i], h[j]
            if ri is None or rj is None:
                continue
            inner = [x for x in range(i + 1, j) if lo[x] is not None]
            if not inner:
                continue
            m = min(inner, key=lambda x: lo[x])
            rim = max(ri, rj)
            depth = min(ri, rj) - lo[m]
            if depth < s.pattern_min_height_atr * atr * 1.5:
                continue
            if depth > s.cup_max_depth * rim:
                continue
            if abs(ri - rj) > max(tol, 0.15 * depth):
                continue
            if not (i + 0.2 * span_ <= m <= i + 0.8 * span_):
                continue
            # Nothing inside may poke above the rims: that is two shapes, not a cup.
            if any(h[x] is not None and h[x] > rim + tol for x in inner):
                continue
            near_low = sum(
                1 for x in inner if c[x] is not None and c[x] <= lo[m] + depth / 3
            )
            if near_low < s.cup_round_frac * span_:
                continue
            # Handle: from the right rim until price closes over the rim, or up to
            # cup_handle_max bars. It must pull back, but by no more than half the cup.
            h_end = j
            for x in range(j + 1, min(n, j + 1 + s.cup_handle_max)):
                if c[x] is not None and c[x] > rim + tol:
                    break
                h_end = x
            if h_end - j < 3:
                continue
            hl = min(
                range(j + 1, h_end + 1),
                key=lambda x: lo[x] if lo[x] is not None else float("inf"),
            )
            if lo[hl] is None:
                continue
            pull = rj - lo[hl]
            if pull < 0.5 * atr or pull > 0.5 * depth:
                continue
            st = _resolve(
                c, v, hl + 1, trigger=rim, invalidation=lo[hl],
                bias_down=False, tol=tol, med_vol=med_vol, s=s,
            )
            q1 = i + (m - i) // 2
            q3 = m + (j - m) // 2
            raw = [(i, ri), (q1, lo[q1] if lo[q1] is not None else lo[m]), (m, lo[m]),
                   (q3, lo[q3] if lo[q3] is not None else lo[m]), (j, rj), (hl, lo[hl])]
            pts: list[tuple[int, float]] = []
            for p in raw:
                if not pts or p[0] > pts[-1][0]:
                    pts.append(p)
            add(_shape(
                "cup_and_handle", "Cup & handle", "bullish", d, pts,
                {
                    "neckline": round(rim, 2),
                    "height": round(depth, 2),
                    "target": round(rim + depth, 2),
                    "target_basis": "cup depth projected from the rim",
                    **st,
                },
            ))

    # ---------------------------------------------------------- flag and pennant
    # A sharp pole, then a shallow consolidation. Both are continuation shapes, so
    # the pole's direction is the bias and the consolidation must lean against it (a
    # flag) or converge (a pennant).
    for end_i in range(s.pattern_pole_bars + s.pattern_min_sep, n):
        p_start = end_i - s.pattern_pole_bars
        c0, c1 = c[p_start], c[end_i - s.pattern_flag_bars] if end_i - s.pattern_flag_bars >= 0 else None
        if c0 is None or c1 is None or c0 <= 0:
            continue
        pole = c1 - c0
        if abs(pole) < s.pattern_pole_atr * atr:
            continue
        seg_lo = end_i - s.pattern_flag_bars
        seg = [x for x in range(seg_lo, end_i + 1) if c[x] is not None]
        if len(seg) < s.pattern_flag_bars // 2:
            continue
        hi_seg = max(h[x] for x in seg if h[x] is not None)
        lo_seg = min(lo[x] for x in seg if lo[x] is not None)
        rng = hi_seg - lo_seg
        # The consolidation has to be small relative to the pole, or it is not a
        # pause in a move -- it is a new move.
        if rng > abs(pole) * s.pattern_flag_max_range:
            continue
        first, last_ = seg[0], seg[-1]
        drift = c[last_] - c[first]
        against = (pole > 0 and drift <= 0) or (pole < 0 and drift >= 0)
        name = "flag" if against else "pennant"
        bias = "bullish" if pole > 0 else "bearish"
        # CONTINUATION shape: the pole sets the thesis, so a bullish flag is confirmed
        # by an UP break and refuted by a down one. Using the neutral range resolver
        # here produced "Flag / CONFIRMED / bullish / broke down" -- the same
        # contradiction the reversal patterns had, in a different shape.
        st = _resolve(
            c, v, end_i + 1,
            trigger=hi_seg if pole > 0 else lo_seg,
            invalidation=lo_seg if pole > 0 else hi_seg,
            bias_down=pole < 0, tol=tol, med_vol=med_vol, s=s,
        )
        tgt = (hi_seg + abs(pole)) if pole > 0 else (lo_seg - abs(pole))
        add(_shape(
            name, "Flag" if against else "Pennant", bias, d,
            [(p_start, c0), (first, c[first]), (last_, c[last_])],
            {
                "pole": round(pole, 2),
                "height": round(abs(pole), 2),
                "target": round(tgt, 2),
                "target_basis": "flagpole length projected from the breakout",
                "upper": [
                    {"time": _fmt(d[first]), "value": round(hi_seg, 2)},
                    {"time": _fmt(d[last_]), "value": round(hi_seg, 2)},
                ],
                "lower": [
                    {"time": _fmt(d[first]), "value": round(lo_seg, 2)},
                    {"time": _fmt(d[last_]), "value": round(lo_seg, 2)},
                ],
                **st,
            },
        ))
        break  # the most recent qualifying pole only; older flags are history

    # --------------------------------------------------------------- age & rank
    # A pattern that resolved eight months ago is chart history, not a reason to do
    # anything, and leaving it on screen is how a chart ends up carrying every shape
    # in the textbook at once. Anything whose story finished more than
    # `pattern_max_age` sessions ago is dropped; anything still FORMING is kept
    # whatever its age, because an unresolved shape is live by definition.
    def end_index(p: dict[str, Any]) -> int:
        return next((x for x, dd in enumerate(d) if _fmt(dd) == p["to"]), 0)

    def age(p: dict[str, Any]) -> int:
        ri = p.get("resolved_index")
        return (n - 1) - (ri if ri is not None else end_index(p))

    fresh = [
        p for p in pats
        if p["state"] == "forming" or age(p) <= s.pattern_max_age
    ]
    aged_out = len(pats) - len(fresh)

    # An invalidated pattern is a shape that was proved wrong. Worth reporting while
    # it is recent -- it says something about where price refused to turn -- but it
    # never outranks a live one.
    ORDER = {"confirmed": 0, "forming": 1, "failed": 2, "invalidated": 3}

    # ONE SHAPE PER STRETCH OF CHART, not one per name.
    # The old rule kept one instance of each NAME, so a double top, a double bottom
    # and an inverse head and shoulders could all be drawn over the same six pivots --
    # three zig-zags stacked on one another, two of them contradicting the third.
    # Now shapes compete for TIME: a candidate is dropped if it overlaps an
    # already-kept shape by more than pattern_max_overlap of the shorter one. Ranking
    # decides who wins -- state first (a confirmed shape outranks one that was proved
    # wrong), then specificity (a triple top outranks the double top inside it), then
    # recency. Two separate double bottoms months apart are both kept.
    SPEC = {
        "head_and_shoulders": 3, "inverse_head_and_shoulders": 3,
        "triple_top": 3, "triple_bottom": 3, "cup_and_handle": 3,
        "ascending_triangle": 2, "descending_triangle": 2, "symmetrical_triangle": 2,
        "rising_wedge": 2, "falling_wedge": 2, "rectangle": 2, "flag": 2, "pennant": 2,
        "ascending_channel": 1, "descending_channel": 1, "broadening": 1,
        "double_top": 1, "double_bottom": 1,
    }

    def span_of(p: dict[str, Any]) -> tuple[str, str]:
        return p["from"], p["to"]

    def overlap(a: dict[str, Any], b: dict[str, Any]) -> float:
        a0, a1 = span_of(a)
        b0, b1 = span_of(b)
        ia = [x for x, dd in enumerate(d) if a0 <= _fmt(dd) <= a1]
        ib = [x for x, dd in enumerate(d) if b0 <= _fmt(dd) <= b1]
        if not ia or not ib:
            return 0.0
        inter = max(0, min(ia[-1], ib[-1]) - max(ia[0], ib[0]))
        shorter = max(1, min(ia[-1] - ia[0], ib[-1] - ib[0]))
        return inter / shorter

    fresh.sort(key=lambda p: (
        ORDER.get(p["state"], 9), -SPEC.get(p["name"], 0), age(p),
        -(p.get("touches") or 0),
    ))
    unique: list[dict[str, Any]] = []
    suppressed = 0
    for p in fresh:
        if any(overlap(p, k) > s.pattern_max_overlap for k in unique):
            suppressed += 1
            continue
        p["age_sessions"] = age(p)
        unique.append(p)
    unique = unique[: s.pattern_max]
    for i, p in enumerate(unique):
        p["id"] = i

    for i, t in enumerate(tls):
        t["id"] = i

    log.info(
        "patterns_detected",
        lookback=look,
        trendlines=len(tls),
        found=len(pats),
        aged_out=aged_out,
        suppressed=suppressed,
        kept=len(unique),
        names=[f'{p["name"]}:{p["state"]}' for p in unique],
    )

    return {
        "available": bool(tls or unique),
        "reason": None if (tls or unique) else "no trendline or pattern met the rules",
        "trendlines": tls,
        "patterns": unique,
        "tolerance": round(tol, 2),
        "lookback_sessions": look,
        "found": len(pats),
        "aged_out": aged_out,
        "suppressed": suppressed,
        "close": round(last_close, 2) if last_close else None,
        "params": {
            "pivot_span": span,
            "tol_atr": s.pattern_tol_atr,
            "min_touches": s.trend_min_touches,
            "volume_mult": s.pattern_volume_mult,
            "fakeout_bars": s.pattern_fakeout_bars,
        },
        "notes": {
            "unvalidated": (
                "Geometric descriptions of bars that have already closed. Unbacktested: "
                "nothing here establishes that these shapes predict anything."
            ),
            "targets": (
                "Targets are the textbook measured move -- the pattern's height "
                "projected from the break. Reported because it is the convention and "
                "because it is checkable, not because price is expected to reach it."
            ),
            "volume": (
                f"A break is marked volume-confirmed when that session traded at "
                f"{s.pattern_volume_mult}x the 20-day median or more. Low-volume breaks "
                "are shown, not hidden -- they are the classic fakeout."
            ),
            "states": (
                "confirmed = broke the way the shape implies. invalidated = broke the "
                "other way, so the shape was wrong. failed = broke correctly then "
                "closed straight back. forming = not yet resolved."
            ),
            "fakeout": (
                f"A break that closes back inside within {s.pattern_fakeout_bars} "
                "sessions is reported as failed rather than quietly dropped."
            ),
        },
    }

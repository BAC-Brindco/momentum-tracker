"""Support and resistance, derived from swing pivots rather than drawn by hand.

WHAT THIS IS
------------
Swing highs and lows are located, clustered into price ZONES, and scored by how many
times price turned there and how recently. A zone below the current close is support,
one above is resistance.

That is one specific, reproducible definition of a notoriously subjective idea. It is
not "the" support and resistance: two competent traders reading the same chart will
mark different levels, and any claim to have found the real ones would be false. What
this does guarantee is that the same inputs always produce the same zones, that every
zone can be traced back to the dated bars that formed it, and that the parameters
which decide the answer are named rather than hidden.

NO EDGE IS CLAIMED
------------------
Consistent with the rest of this app: these zones are unbacktested. Nothing here
establishes that price respects them, that a break means anything, or that trading
them is profitable. `touches` counts history; it does not predict.

THE CONFIRMATION LAG IS REAL AND IS REPORTED
--------------------------------------------
A swing high at bar i is only knowable once `span` further bars have closed below it.
So the most recent `span` sessions CANNOT contain a confirmed pivot, and this module
will never emit one there.

That is a feature, not a limitation to engineer around, and the alternative is the
classic repainting indicator: a "level" that appears at today's high, looks
prescient, and vanishes tomorrow when price exceeds it. Every zone here was formed by
bars that had already closed, which is the same discipline the rest of the app applies
to entries -- see the next-open rule. `confirmation_lag_sessions` states it in the
payload so a reader knows why nothing is marked at this week's high.

WHY ZONES AND NOT LINES
-----------------------
Price does not turn at a number, it turns in a region, and a hairline at 1,247.30
implies a precision that the underlying observation cannot support. So pivots within
`sr_cluster_atr` x ATR of each other become one zone with a low and a high.

The tolerance scales with ATR rather than being a fixed percentage because the
question "are these two turns at the same level?" means something different for a name
that moves 1% a day than for one that moves 6%. A fixed band would merge unrelated
turns in a volatile name and split a single level in a quiet one.

POLARITY FLIPS ARE OBSERVED, NOT ASSUMED
----------------------------------------
A zone built from swing HIGHS that now sits BELOW the close is reported with
`flipped: true` -- former resistance that price has since cleared. The observation is
factual: those bars were turning points, and price is now above them. Whether such a
level then acts as support is exactly the sort of claim this module does not make.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import structlog

from app.config import Settings, get_settings

log = structlog.get_logger(__name__)


def swing_pivots(
    highs: list[float | None],
    lows: list[float | None],
    span: int,
) -> tuple[list[int], list[int]]:
    """Indices of confirmed swing highs and lows.

    A swing high is a bar whose high is the maximum of the `span` bars on each side.
    Ties are resolved to the EARLIEST bar of a flat top, so a three-day plateau
    contributes one pivot rather than three stacked at the same price -- otherwise a
    consolidation would out-score a level that price genuinely turned at repeatedly.

    The last `span` bars are never candidates: their windows are incomplete, and
    emitting a pivot there is what makes an indicator repaint.
    """
    n = len(highs)
    hi_idx: list[int] = []
    lo_idx: list[int] = []
    if n < 2 * span + 1:
        return hi_idx, lo_idx

    for i in range(span, n - span):
        h = highs[i]
        lo = lows[i]
        window = range(i - span, i + span + 1)

        if h is not None:
            hs = [highs[j] for j in window if highs[j] is not None]
            if hs and h >= max(hs):
                # Earliest bar of a flat top only.
                earlier = [
                    j for j in range(i - span, i)
                    if highs[j] is not None and highs[j] >= h
                ]
                if not earlier:
                    hi_idx.append(i)

        if lo is not None:
            ls = [lows[j] for j in window if lows[j] is not None]
            if ls and lo <= min(ls):
                earlier = [
                    j for j in range(i - span, i)
                    if lows[j] is not None and lows[j] <= lo
                ]
                if not earlier:
                    lo_idx.append(i)

    return hi_idx, lo_idx


def _cluster(points: list[dict[str, Any]], tolerance: float) -> list[list[dict]]:
    """Group pivots into zones no wider than `tolerance`.

    The width bound is the whole point, and getting it wrong is not subtle. The
    obvious implementation -- start a new cluster when the gap to the PREVIOUS price
    exceeds the tolerance -- is single-linkage, and it chains: a ladder of pivots each
    just inside the tolerance merges into one enormous zone. On the first name tested
    that produced a "level" spanning 227.80 to 312.00, 37% of the share price, with 14
    touches and a score high enough to rank first. A band that wide is not a level; it
    is most of the chart, and it would have been the most prominent thing drawn on it.

    So the span is measured from the cluster's LOW, not from the last point admitted,
    which bounds every zone at `tolerance` by construction. Walking upward from the
    lowest price keeps it deterministic.

    The cost is honest and worth naming: a genuine level sitting exactly on a boundary
    can be split into two adjacent zones. That is the better failure -- two tight
    zones next to each other are readable, and a reader can see they are adjacent,
    whereas one 37% band silently claims something false.
    """
    if not points:
        return []
    ordered = sorted(points, key=lambda p: p["price"])
    clusters: list[list[dict]] = [[ordered[0]]]
    for p in ordered[1:]:
        if p["price"] - clusters[-1][0]["price"] <= tolerance:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    return clusters


def zones(
    dates: list[dt.date],
    highs: list[float | None],
    lows: list[float | None],
    close: float,
    atr: float | None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Support and resistance zones for one security, newest data last.

    `close` and `atr` are the latest values; the caller already has them.
    """
    s = settings or get_settings()
    span = s.sr_pivot_span

    if atr is None or atr <= 0 or close is None or close <= 0:
        return {
            "available": False,
            "reason": "no ATR or close to scale the clustering tolerance by",
            "zones": [],
        }

    # The window actually searched. Older pivots are excluded rather than decayed to
    # nothing: a level from four years ago is not weak evidence, it is evidence about
    # a different market, and keeping it would put lines on the chart that no current
    # participant remembers.
    lookback = min(len(dates), s.sr_lookback)
    start = len(dates) - lookback
    d = dates[start:]
    h = highs[start:]
    lo = lows[start:]

    hi_idx, lo_idx = swing_pivots(h, lo, span)
    if not hi_idx and not lo_idx:
        return {
            "available": False,
            "reason": (
                f"no confirmed swing pivot in the last {lookback} sessions at "
                f"span={span}"
            ),
            "zones": [],
        }

    pivots = [
        {"i": i, "date": d[i], "price": float(h[i]), "kind": "high"} for i in hi_idx
    ] + [
        {"i": i, "date": d[i], "price": float(lo[i]), "kind": "low"} for i in lo_idx
    ]

    tolerance = s.sr_cluster_atr * atr
    last_i = len(d) - 1

    out: list[dict[str, Any]] = []
    for group in _cluster(pivots, tolerance):
        if len(group) < s.sr_min_touches:
            continue
        prices = [p["price"] for p in group]
        z_lo, z_hi = min(prices), max(prices)
        mid = (z_lo + z_hi) / 2.0
        last_touch = max(p["i"] for p in group)
        sessions_since = last_i - last_touch
        n_high = sum(1 for p in group if p["kind"] == "high")

        # Score = touches, discounted by how long ago the level was last respected.
        # Linear decay to zero across the lookback: a heuristic, chosen for being
        # legible rather than fitted, and NOT validated against outcomes. It orders
        # the list; it is not a probability and must not be read as one.
        recency = max(0.0, 1.0 - (sessions_since / lookback))
        score = len(group) * (0.4 + 0.6 * recency)

        out.append(
            {
                "kind": "resistance" if mid > close else "support",
                "lo": round(z_lo, 2),
                "hi": round(z_hi, 2),
                "mid": round(mid, 2),
                "width_pct": round(100.0 * (z_hi - z_lo) / mid, 2) if mid else None,
                "touches": len(group),
                "from_highs": n_high,
                "from_lows": len(group) - n_high,
                # Former resistance price has since cleared, or former support it has
                # since lost. Factual: these bars were turning points and price is now
                # the other side of them. No claim about what happens next.
                "flipped": (mid < close and n_high > len(group) - n_high)
                or (mid > close and n_high < len(group) - n_high),
                "first_touch": min(p["date"] for p in group).isoformat(),
                "last_touch": max(p["date"] for p in group).isoformat(),
                "sessions_since_touch": sessions_since,
                # Distance in ATR is the useful one: "0.4 ATR away" says whether the
                # level is in play today in a way a rupee figure cannot.
                "dist_pct": round(100.0 * (mid - close) / close, 2),
                "dist_atr": round((mid - close) / atr, 2),
                "score": round(score, 2),
                "pivots": [
                    {"date": p["date"].isoformat(), "price": round(p["price"], 2),
                     "kind": p["kind"]}
                    for p in sorted(group, key=lambda p: p["date"])
                ],
            }
        )

    # Zones too far away to matter are dropped. A level 20 ATR below the close is a
    # true fact about 2023 and useless on a chart someone is reading to decide
    # something today: it cannot be reached in any horizon this app addresses, and it
    # crowds out levels that can. Measured in ATR, not percent, for the same reason
    # the distances are reported that way.
    near = [z for z in out if abs(z["dist_atr"]) <= s.sr_max_dist_atr]
    dropped_far = len(out) - len(near)

    near.sort(key=lambda z: z["score"], reverse=True)
    kept = near[: s.sr_max_zones]
    # Back into price order for drawing, so the chart legend reads top-down.
    kept.sort(key=lambda z: z["mid"], reverse=True)
    # A stable id per zone, assigned in that drawing order, so the UI can show and
    # hide zones one at a time and the table's rows line up with the chart's lines.
    for i, z in enumerate(kept):
        z["id"] = i

    log.info(
        "sr_zones_built",
        pivots=len(pivots),
        clusters=len(out),
        dropped_far=dropped_far,
        kept=len(kept),
        tolerance=round(tolerance, 2),
    )

    return {
        "available": bool(kept),
        "reason": None if kept else (
            f"{dropped_far} zone(s) found but all further than {s.sr_max_dist_atr} ATR "
            "from the close"
            if dropped_far else
            f"no price attracted {s.sr_min_touches} or more swing pivots within "
            f"{s.sr_cluster_atr} ATR"
        ),
        "zones": kept,
        "close": round(close, 2),
        "atr": round(atr, 2),
        "tolerance": round(tolerance, 2),
        "pivots_found": len(pivots),
        "clusters_found": len(out),
        "dropped_too_far": dropped_far,
        # Stated so "no resistance" is readable as an observation rather than as a
        # gap in the data: a name at the top of its range genuinely has nothing
        # overhead, which is itself worth knowing.
        "resistance_count": sum(1 for z in kept if z["kind"] == "resistance"),
        "support_count": sum(1 for z in kept if z["kind"] == "support"),
        "lookback_sessions": lookback,
        # Why nothing is ever marked at this week's high.
        "confirmation_lag_sessions": span,
        "params": {
            "pivot_span": span,
            "lookback": s.sr_lookback,
            "cluster_atr": s.sr_cluster_atr,
            "min_touches": s.sr_min_touches,
            "max_zones": s.sr_max_zones,
            "max_dist_atr": s.sr_max_dist_atr,
        },
        "notes": {
            "method": (
                f"Swing highs/lows confirmed by {span} bars each side, clustered "
                f"within {s.sr_cluster_atr} x ATR, ranked by touch count discounted "
                "for age."
            ),
            "lag": (
                f"A pivot is only confirmed {span} sessions after it forms, so the "
                f"last {span} sessions never contain one. This is deliberate: marking "
                "today's high as a level is how an indicator repaints."
            ),
            "subjectivity": (
                "One reproducible definition of a subjective idea, not the definitive "
                "levels. Unbacktested: touch counts describe history and predict "
                "nothing."
            ),
        },
    }

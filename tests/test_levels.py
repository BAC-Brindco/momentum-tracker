"""Support/resistance zones: the pivot rule, the width bound, and the lookahead ban.

Every failure this guards against is silent. A repainting pivot, a zone that quietly
spans a third of the chart, or a level built from a bar that had not closed yet all
render as perfectly ordinary dotted lines -- and each is worse than drawing nothing,
because a line on a chart is read as evidence.

Hand-built series where the answer is known by construction, so a regression shows up
as a wrong number rather than as a plausible-looking chart.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.config import Settings
from momentum import levels


def S(**over) -> Settings:
    return Settings(**over)


def _dates(n: int) -> list[dt.date]:
    # Calendar days are fine here: this module never reasons about the gap between
    # sessions, only their order.
    return [dt.date(2026, 1, 1) + dt.timedelta(days=i) for i in range(n)]


# ------------------------------------------------------------------ swing pivots
def test_finds_an_obvious_peak_and_trough():
    highs = [10, 11, 12, 13, 20, 13, 12, 11, 10]
    lows = [9, 8, 7, 6, 5, 6, 7, 8, 9]
    hi, lo = levels.swing_pivots(highs, lows, span=2)
    assert 4 in hi, "the peak at index 4 was not found"
    assert 4 in lo, "the trough at index 4 was not found"


def test_the_last_span_bars_can_never_hold_a_pivot():
    """The lookahead ban, and the reason the zones do not repaint.

    A pivot at bar i is only knowable once `span` further bars have closed. Emitting
    one in the final `span` bars would mark today's high as a level -- which looks
    prescient right up until tomorrow, when price exceeds it and the line moves.
    """
    span = 3
    n = 30
    highs = [10.0] * n
    lows = [5.0] * n
    highs[n - 1] = 99.0  # today is the highest bar there has ever been
    lows[n - 1] = 0.5
    hi, lo = levels.swing_pivots(highs, lows, span)
    assert all(i < n - span for i in hi), "a pivot was emitted inside the unconfirmed tail"
    assert all(i < n - span for i in lo)
    assert n - 1 not in hi


def test_a_flat_top_contributes_one_pivot_not_three():
    """Otherwise a consolidation out-scores a level price genuinely turned at."""
    highs = [10, 11, 20, 20, 20, 11, 10, 9, 8]
    lows = [1, 2, 3, 3, 3, 2, 1, 1, 1]
    hi, _ = levels.swing_pivots(highs, lows, span=2)
    assert len(hi) == 1, f"flat top produced {len(hi)} pivots"
    assert hi[0] == 2, "the EARLIEST bar of the plateau should be the pivot"


def test_too_short_a_series_yields_nothing_rather_than_raising():
    hi, lo = levels.swing_pivots([1.0, 2.0], [1.0, 2.0], span=5)
    assert hi == [] and lo == []


def test_nulls_do_not_crash_or_become_pivots():
    highs = [10, None, 12, 13, 20, 13, 12, None, 10]
    lows = [9, None, 7, 6, 5, 6, 7, None, 9]
    hi, lo = levels.swing_pivots(highs, lows, span=2)
    assert 1 not in hi and 7 not in hi


# ------------------------------------------------------------------- clustering
def test_no_zone_is_ever_wider_than_the_tolerance():
    """THE regression test for this module.

    Single-linkage clustering chains: a ladder of pivots each just inside the
    tolerance merges into one enormous band. On the first real name tested that
    produced a "level" spanning 227.80 to 312.00 -- 37% of the share price, 14
    touches, and top of the ranking. It renders exactly like a tight level.

    The ladder below is that failure in miniature: 12 pivots each 1.0 apart with a
    tolerance of 1.5. Single-linkage returns one cluster spanning 11.0.
    """
    pts = [{"price": 100.0 + i, "kind": "low"} for i in range(12)]
    tol = 1.5
    clusters = levels._cluster(pts, tol)
    for c in clusters:
        span = max(p["price"] for p in c) - min(p["price"] for p in c)
        assert span <= tol + 1e-9, f"cluster spans {span}, tolerance is {tol}"
    assert len(clusters) > 1, "the ladder chained into a single cluster"


def test_genuinely_close_pivots_still_merge():
    pts = [{"price": p, "kind": "high"} for p in (100.0, 100.4, 100.8)]
    assert len(levels._cluster(pts, 1.5)) == 1


def test_distant_pivots_stay_separate():
    pts = [{"price": p, "kind": "high"} for p in (100.0, 140.0, 180.0)]
    assert len(levels._cluster(pts, 1.5)) == 3


def test_clustering_is_deterministic_regardless_of_input_order():
    import random

    pts = [{"price": p, "kind": "low"} for p in (10.0, 10.5, 30.0, 30.4, 55.0)]
    first = [[p["price"] for p in c] for c in levels._cluster(list(pts), 1.0)]
    for _ in range(5):
        shuffled = pts[:]
        random.shuffle(shuffled)
        assert [[p["price"] for p in c] for c in levels._cluster(shuffled, 1.0)] == first


# ------------------------------------------------------------------- the zones
def _series_with_a_level_at(price: float, n: int = 120):
    """A series that repeatedly turns down at `price`, so a zone must be found."""
    highs, lows = [], []
    for i in range(n):
        if i % 20 == 10:
            highs.append(price)
            lows.append(price - 8)
        else:
            highs.append(price - 12 + (i % 5))
            lows.append(price - 22 + (i % 5))
    return highs, lows


def test_a_repeatedly_touched_price_becomes_a_zone():
    n = 120
    highs, lows = _series_with_a_level_at(200.0, n)
    z = levels.zones(_dates(n), highs, lows, close=170.0, atr=4.0, settings=S())
    assert z["available"], z.get("reason")
    assert any(zz["lo"] <= 200.0 <= zz["hi"] for zz in z["zones"]), z["zones"]


def test_a_zone_above_the_close_is_resistance_and_below_is_support():
    n = 120
    highs, lows = _series_with_a_level_at(200.0, n)
    above = levels.zones(_dates(n), highs, lows, close=170.0, atr=4.0, settings=S())
    hit = next(zz for zz in above["zones"] if zz["lo"] <= 200.0 <= zz["hi"])
    assert hit["kind"] == "resistance"
    assert hit["dist_atr"] > 0


def test_a_single_touch_is_not_a_level():
    """A price touched once is a high. min_touches makes `touches` mean something."""
    n = 120
    highs = [100.0 + (i % 7) for i in range(n)]
    lows = [80.0 + (i % 5) for i in range(n)]
    highs[60] = 500.0  # one lone spike
    z = levels.zones(_dates(n), highs, lows, close=100.0, atr=3.0,
                     settings=S(sr_min_touches=2))
    assert not any(zz["lo"] <= 500.0 <= zz["hi"] for zz in z.get("zones", []))


def test_zones_further_than_the_cap_are_dropped_and_counted():
    n = 120
    highs, lows = _series_with_a_level_at(200.0, n)
    # 200 is 30 away from a close of 170; at ATR 1.0 that is 30 ATR.
    z = levels.zones(_dates(n), highs, lows, close=170.0, atr=1.0,
                     settings=S(sr_max_dist_atr=5.0))
    assert not any(zz["lo"] <= 200.0 <= zz["hi"] for zz in z.get("zones", []))
    assert z["dropped_too_far"] >= 1
    # And the reason says so, rather than implying nothing was found at all.
    if not z["available"]:
        assert "further than" in (z["reason"] or "")


def test_no_atr_is_reported_not_guessed():
    """The tolerance scales with ATR; without one there is no honest zone width."""
    z = levels.zones(_dates(50), [1.0] * 50, [1.0] * 50, close=1.0, atr=None,
                     settings=S())
    assert z["available"] is False
    assert "ATR" in z["reason"]


def test_confirmation_lag_is_published():
    """The UI has to be able to explain why this week's high carries no line."""
    n = 120
    highs, lows = _series_with_a_level_at(200.0, n)
    z = levels.zones(_dates(n), highs, lows, close=170.0, atr=4.0,
                     settings=S(sr_pivot_span=7))
    assert z["confirmation_lag_sessions"] == 7
    assert "repaint" in z["notes"]["lag"]


def test_every_zone_is_traceable_to_dated_bars():
    """A level with no provenance is an assertion. Each must name its pivots."""
    n = 120
    highs, lows = _series_with_a_level_at(200.0, n)
    z = levels.zones(_dates(n), highs, lows, close=170.0, atr=4.0, settings=S())
    for zz in z["zones"]:
        assert len(zz["pivots"]) == zz["touches"]
        assert zz["first_touch"] <= zz["last_touch"]
        assert zz["from_highs"] + zz["from_lows"] == zz["touches"]
        for p in zz["pivots"]:
            assert zz["lo"] <= p["price"] <= zz["hi"]


def test_no_edge_is_claimed_anywhere_in_the_payload():
    """Consistent with the app's disclaimer, and pinned so it cannot quietly drop."""
    n = 120
    highs, lows = _series_with_a_level_at(200.0, n)
    z = levels.zones(_dates(n), highs, lows, close=170.0, atr=4.0, settings=S())
    blob = " ".join(z["notes"].values()).lower()
    assert "unbacktested" in blob
    assert "predict" in blob or "not the definitive" in blob

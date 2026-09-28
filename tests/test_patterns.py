"""Trendlines, chart patterns and breakout state.

WHY THIS FILE IS LONG
---------------------
Pattern recognition is the part of technical analysis most prone to finding faces in
clouds, and the failure mode is not a crash -- it is a plausible-looking shape drawn
over noise. A detector that reports a double top, a double bottom and a head and
shoulders on the same chart, all "broken out", is worse than one that reports nothing:
it looks like analysis.

That is not hypothetical. The first working version did exactly that on every name in
the sample, because it tested both boundaries of a reversal pattern symmetrically -- so
a double top whose price later broke UP came back labelled a successful breakout. The
directional tests below exist to keep that fixed.

Series are hand-built so the right answer is known by construction. Where a test uses
live data it asserts invariants rather than specific shapes, because which patterns
exist in the market on a given day is not something a test should pin.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.config import Settings
from momentum import patterns


def S(**over) -> Settings:
    return Settings(**over)


def days(n: int) -> list[dt.date]:
    return [dt.date(2026, 1, 1) + dt.timedelta(days=i) for i in range(n)]


def flat(n: int, v: float) -> list[float]:
    return [v] * n


# ============================================================== series builders
def zigzag(points: list[tuple[int, float]], n: int) -> list[float]:
    """A close series that passes through (index, price) and interpolates between."""
    out = [0.0] * n
    pts = sorted(points)
    for a, b in zip(pts, pts[1:]):
        (i, pi), (j, pj) = a, b
        for k in range(i, j + 1):
            out[k] = pi + (pj - pi) * (k - i) / max(1, j - i)
    for k in range(0, pts[0][0]):
        out[k] = pts[0][1]
    for k in range(pts[-1][0], n):
        out[k] = pts[-1][1]
    return out


def ohlc(closes: list[float], pad: float = 0.5):
    """Highs/lows hugging the closes, so swing pivots land on the turning points."""
    highs = [c + pad for c in closes]
    lows = [c - pad for c in closes]
    return highs, lows, closes


# ================================================================= trendlines
def test_trendline_through_three_rising_lows():
    n = 120
    closes = zigzag(
        [(0, 100), (10, 90), (20, 105), (40, 100), (55, 118), (75, 112), (95, 130),
         (119, 128)],
        n,
    )
    h, lo, c = ohlc(closes)
    d = days(n)
    hi_idx, lo_idx = patterns.swing_pivots(h, lo, 5)
    tls = patterns.trendlines(d, h, lo, c, hi_idx, lo_idx, tol=3.0,
                              settings=S(trend_min_touches=2, trend_min_span=10))
    sup = [t for t in tls if t["kind"] == "support"]
    assert sup, "no support trendline found under a series of rising lows"
    assert any(t["direction"] == "rising" for t in sup)


def test_a_line_price_has_closed_through_is_not_a_trendline():
    """The validity rule, and the whole reason this is not "any two points joined".

    Without it every pair of pivots is a line, most of them cutting straight through
    the price action they claim to describe.
    """
    n = 90
    # Two lows at the same level, but price collapses far below between them.
    closes = zigzag([(0, 100), (20, 80), (45, 20), (70, 80), (89, 85)], n)
    h, lo, c = ohlc(closes)
    d = days(n)
    hi_idx, lo_idx = patterns.swing_pivots(h, lo, 5)
    tls = patterns.trendlines(d, h, lo, c, hi_idx, lo_idx, tol=2.0,
                              settings=S(trend_min_touches=2, trend_min_span=10))
    for t in (x for x in tls if x["kind"] == "support"):
        # No surviving support line may sit above the crash low over its own span.
        assert min(p["value"] for p in t["points"]) <= 30 + 2.0


def test_trendlines_far_from_price_are_dropped():
    """A line projecting to 235 under a 635 price is a drawing of last winter."""
    n = 200
    closes = zigzag([(0, 100), (40, 90), (80, 95), (199, 600)], n)
    h, lo, c = ohlc(closes)
    d = days(n)
    hi_idx, lo_idx = patterns.swing_pivots(h, lo, 5)
    tight = patterns.trendlines(
        d, h, lo, c, hi_idx, lo_idx, tol=2.0,
        settings=S(trend_min_touches=2, trend_min_span=10,
                   trend_max_dist_atr=1.0, pattern_tol_atr=0.5),
    )
    loose = patterns.trendlines(
        d, h, lo, c, hi_idx, lo_idx, tol=2.0,
        settings=S(trend_min_touches=2, trend_min_span=10,
                   trend_max_dist_atr=999.0, pattern_tol_atr=0.5),
    )
    assert len(tight) <= len(loose)


def test_a_trendline_is_two_points_not_one_per_bar():
    """A straight line is defined by its endpoints; a value per bar invents data."""
    n = 120
    closes = zigzag([(0, 100), (20, 90), (50, 100), (80, 110), (119, 118)], n)
    h, lo, c = ohlc(closes)
    d = days(n)
    hi_idx, lo_idx = patterns.swing_pivots(h, lo, 5)
    for t in patterns.trendlines(d, h, lo, c, hi_idx, lo_idx, 3.0,
                                 S(trend_min_touches=2, trend_min_span=10)):
        assert len(t["points"]) == 2


# ================================================================ double top
def _double_top_series(n=140, peak=120.0, trough=100.0, end=95.0):
    return zigzag(
        [(0, 90), (25, peak), (45, trough), (70, peak), (95, trough), (n - 1, end)], n
    )


def test_double_top_is_found_and_confirmed_on_a_neckline_break():
    n = 140
    c = _double_top_series(n, end=85.0)          # closes well below the trough
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    dt_ = [p for p in out["patterns"] if p["name"] == "double_top"]
    assert dt_, [p["name"] for p in out["patterns"]]
    p = dt_[0]
    assert p["state"] == "confirmed"
    assert p["direction"] == "down"
    assert p["bias"] == "bearish"


def test_a_double_top_that_breaks_upward_is_INVALIDATED_not_broken_out():
    """THE regression test for this module.

    A double top is a claim that price breaks DOWN through the neckline. The first
    version tested both boundaries symmetrically and returned "broken_up" here, which
    made every chart carry a successful double top, a successful double bottom and a
    successful head and shoulders simultaneously.
    """
    n = 140
    c = _double_top_series(n, end=150.0)         # blasts through both peaks instead
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    dt_ = [p for p in out["patterns"] if p["name"] == "double_top"]
    if dt_:
        assert dt_[0]["state"] == "invalidated", dt_[0]["state"]
        assert dt_[0]["state"] not in ("confirmed", "broken_up")


def test_double_bottom_mirrors_it():
    n = 140
    c = zigzag([(0, 130), (25, 100), (45, 120), (70, 100), (95, 120), (n - 1, 140)], n)
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    db = [p for p in out["patterns"] if p["name"] == "double_bottom"]
    assert db
    assert db[0]["bias"] == "bullish"
    assert db[0]["state"] == "confirmed"
    assert db[0]["direction"] == "up"


def test_two_extremes_too_close_together_are_not_a_double_top():
    """Two highs three sessions apart are one high with a wobble in it."""
    n = 80
    c = zigzag([(0, 90), (20, 120), (23, 116), (26, 120), (60, 100), (79, 95)], n)
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S(pattern_min_sep=10))
    for p in out["patterns"]:
        if p["name"] == "double_top":
            a = dt.date.fromisoformat(p["from"])
            b = dt.date.fromisoformat(p["to"])
            assert (b - a).days >= 10


def test_a_shallow_reaction_is_a_range_not_a_double_top():
    """min_height stops a flat stretch with two ticks in it becoming a pattern."""
    n = 140
    c = _double_top_series(n, peak=120.0, trough=119.0, end=100.0)
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=5.0, med_vol=1000.0,
                          settings=S(pattern_min_height_atr=1.5))
    assert not [p for p in out["patterns"] if p["name"] == "double_top"]


# ======================================================= head and shoulders
def test_head_and_shoulders_and_its_measured_target():
    # n is deliberately tight. The first draft ran to 180 bars and the pattern was
    # correctly AGED OUT -- it resolved 57 sessions before the last bar, past
    # pattern_max_age. The detector was right and the fixture was wrong, which is
    # worth leaving on the record: a stale shape not being reported is the feature.
    n = 150
    c = zigzag(
        [(0, 90), (20, 110), (35, 100), (60, 130), (85, 100), (110, 110), (125, 95),
         (n - 1, 80)],
        n,
    )
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    hs = [p for p in out["patterns"] if p["name"] == "head_and_shoulders"]
    assert hs, [p["name"] for p in out["patterns"]]
    p = hs[0]
    assert p["bias"] == "bearish"
    # Target = head-to-neckline projected down from the neckline.
    assert p["target"] == pytest.approx(p["neckline"] - p["height"], abs=0.02)
    assert len(p["points"]) == 5   # shoulder, trough, head, trough, shoulder


def test_uneven_shoulders_are_rejected():
    n = 180
    c = zigzag(
        [(0, 90), (20, 110), (35, 100), (60, 130), (85, 100), (110, 60), (130, 55),
         (n - 1, 50)],
        n,
    )
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=1.0, med_vol=1000.0,
                          settings=S(pattern_shoulder_tol_atr=0.5))
    assert not [p for p in out["patterns"] if p["name"] == "head_and_shoulders"]


# ============================================================ breakout state
def test_volume_confirms_a_break_above_the_multiple():
    n = 140
    c = _double_top_series(n, end=85.0)
    h, lo, cc = ohlc(c)
    vols = [1000.0] * n
    for i in range(95, n):
        vols[i] = 5000.0                      # the break trades heavy
    out = patterns.detect(days(n), h, lo, cc, vols, atr=2.0, med_vol=1000.0,
                          settings=S(pattern_volume_mult=1.5))
    p = [x for x in out["patterns"] if x["name"] == "double_top"][0]
    assert p["volume_confirms"] is True
    assert p["volume_ratio"] >= 1.5


def test_a_low_volume_break_is_shown_not_hidden():
    """The article calls a low-volume break the classic fakeout. Reporting it is the
    point; suppressing it would hide the very thing worth being warned about."""
    n = 140
    c = _double_top_series(n, end=85.0)
    h, lo, cc = ohlc(c)
    vols = [1000.0] * n
    for i in range(95, n):
        vols[i] = 200.0
    out = patterns.detect(days(n), h, lo, cc, vols, atr=2.0, med_vol=1000.0,
                          settings=S(pattern_volume_mult=1.5))
    p = [x for x in out["patterns"] if x["name"] == "double_top"][0]
    assert p["volume_confirms"] is False
    assert p["state"] in ("confirmed", "failed")   # reported either way


def test_a_break_that_closes_back_inside_is_a_failure():
    n = 160
    # Breaks the neckline, then snaps straight back above it.
    c = zigzag(
        [(0, 90), (25, 120), (45, 100), (70, 120), (95, 100), (100, 88), (104, 112),
         (n - 1, 112)],
        n,
    )
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=1.0, med_vol=1000.0,
                          settings=S(pattern_fakeout_bars=6))
    dt_ = [p for p in out["patterns"] if p["name"] == "double_top"]
    if dt_:
        assert dt_[0]["state"] in ("failed", "invalidated")
        if dt_[0]["state"] == "failed":
            assert dt_[0]["closed_back_inside"] is True


def test_an_unresolved_shape_is_forming():
    n = 140
    # Two peaks, price still sitting between neckline and highs at the last bar.
    c = _double_top_series(n, peak=120.0, trough=100.0, end=110.0)
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    dt_ = [p for p in out["patterns"] if p["name"] == "double_top"]
    if dt_:
        assert dt_[0]["state"] == "forming"
        assert dt_[0]["direction"] is None


def test_a_directional_pattern_can_never_confirm_against_its_own_bias():
    """THE invariant, across every shape that carries a direction.

    "Flag / CONFIRMED / bullish / broke down" is a contradiction, and it shipped once:
    the reversal patterns were fixed to use the directional resolver while the
    continuation shapes and the directional triangles were left on the neutral one,
    where any break counts as success. This asserts the rule for all of them at once,
    on synthetic series AND on live data, so the next shape added cannot reintroduce it.

    Rectangle and symmetrical triangle are exempt by design: they have no thesis, so
    either break is a legitimate resolution.
    """
    NEUTRAL = {"rectangle", "symmetrical_triangle"}
    expect = {"bullish": "up", "bearish": "down"}

    def check(pats, where):
        for p in pats:
            if p["name"] in NEUTRAL or p["bias"] == "neutral":
                continue
            if p["state"] == "confirmed":
                assert p["direction"] == expect[p["bias"]], (where, p["label"], p["bias"], p["direction"])
            if p["state"] == "invalidated":
                assert p["direction"] != expect[p["bias"]], (where, p["label"], p["bias"], p["direction"])

    # synthetic: a bullish flag that breaks down must be invalidated, never confirmed
    n = 90
    c = zigzag([(0, 100), (20, 160), (30, 152), (45, 150), (60, 110), (n - 1, 105)], n)
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    check(out["patterns"], "synthetic")

    # live
    from app.db import fetch_all
    from momentum import history

    rows = fetch_all(
        "SELECT isin, symbol FROM momentum.candidate "
        "WHERE trade_date = (SELECT max(trade_date) FROM momentum.candidate) "
        "ORDER BY rank LIMIT 6"
    )
    for r in rows:
        try:
            sh = history.build(r["isin"])["shapes"]
        except Exception:  # noqa: BLE001
            continue
        check(sh["patterns"], r["symbol"])


# ================================================================== hygiene
def test_stale_patterns_are_dropped_but_forming_ones_are_kept():
    """A shape that resolved eight months ago is chart history, not a reason to act."""
    n = 240
    c = zigzag(
        [(0, 90), (20, 120), (40, 100), (60, 120), (80, 100), (95, 80), (n - 1, 82)],
        n,
    )
    h, lo, cc = ohlc(c)
    strict = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0,
                             med_vol=1000.0, settings=S(pattern_max_age=5))
    loose = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0,
                            med_vol=1000.0, settings=S(pattern_max_age=999))
    assert len(strict["patterns"]) <= len(loose["patterns"])
    assert strict["aged_out"] >= loose["aged_out"]
    for p in strict["patterns"]:
        assert p["state"] == "forming" or p["age_sessions"] <= 5


def test_each_shape_appears_at_most_once():
    """The same double top found through two pivot pairings is one double top."""
    n = 200
    c = zigzag(
        [(0, 90), (25, 120), (45, 100), (70, 120), (95, 100), (120, 120), (150, 100),
         (n - 1, 85)],
        n,
    )
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    names = [p["name"] for p in out["patterns"]]
    assert len(names) == len(set(names)), names


def test_ids_are_stable_and_dense():
    n = 180
    c = zigzag([(0, 90), (25, 120), (45, 100), (70, 120), (95, 100), (n - 1, 85)], n)
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    assert [p["id"] for p in out["patterns"]] == list(range(len(out["patterns"])))
    assert [t["id"] for t in out["trendlines"]] == list(range(len(out["trendlines"])))


def test_no_atr_is_reported_rather_than_guessed():
    n = 60
    out = patterns.detect(days(n), flat(n, 10.0), flat(n, 10.0), flat(n, 10.0),
                          flat(n, 1.0), atr=None, med_vol=1.0, settings=S())
    assert out["available"] is False
    assert "ATR" in out["reason"]


def test_every_point_is_a_real_session():
    """A shape must not be drawn at a date the chart has no bar for."""
    n = 180
    c = zigzag([(0, 90), (25, 120), (45, 100), (70, 120), (95, 100), (n - 1, 85)], n)
    h, lo, cc = ohlc(c)
    d = days(n)
    valid = {x.isoformat() for x in d}
    out = patterns.detect(d, h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    for p in out["patterns"]:
        for key in ("points", "upper", "lower"):
            for pt in (p.get(key) or []):
                assert pt["time"] in valid, (p["name"], key, pt)
    for t in out["trendlines"]:
        for pt in t["points"]:
            assert pt["time"] in valid


def test_shape_points_are_time_ordered():
    """Lightweight Charts throws on unsorted or duplicated times."""
    n = 180
    c = zigzag([(0, 90), (25, 120), (45, 100), (70, 120), (95, 100), (n - 1, 85)], n)
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    for p in out["patterns"]:
        for key in ("points", "upper", "lower"):
            pts = p.get(key) or []
            times = [x["time"] for x in pts]
            assert times == sorted(times), (p["name"], key)
            assert len(set(times)) == len(times), (p["name"], key)
    for t in out["trendlines"]:
        times = [x["time"] for x in t["points"]]
        assert times == sorted(times) and len(set(times)) == len(times)


def test_no_edge_is_claimed():
    n = 180
    c = zigzag([(0, 90), (25, 120), (45, 100), (70, 120), (95, 100), (n - 1, 85)], n)
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S())
    blob = " ".join(out["notes"].values()).lower()
    assert "unbacktested" in blob
    assert "not because price is expected to reach it" in blob


# ============================================================ against live data
def test_live_names_do_not_produce_contradictory_confirmed_reversals():
    """The faces-in-clouds check, on real data.

    A double top and a double bottom can legitimately coexist in one window at
    different times. Both CONFIRMED and recent would mean price simultaneously broke
    down through one neckline and up through another within days -- which is the
    symptom the directional resolver was written to remove.
    """
    from app.db import fetch_all

    import momentum.features as F
    import momentum.loader as L
    from app.config import get_settings
    from momentum import history

    s = get_settings()
    rows = fetch_all(
        "SELECT isin, symbol FROM momentum.candidate "
        "WHERE trade_date = (SELECT max(trade_date) FROM momentum.candidate) "
        "ORDER BY rank LIMIT 5"
    )
    if not rows:
        pytest.skip("no candidates")
    checked = 0
    for r in rows:
        try:
            sh = history.build(r["isin"])["shapes"]
        except Exception:  # noqa: BLE001
            continue
        checked += 1
        recent = {
            p["name"] for p in sh["patterns"]
            if p["state"] == "confirmed" and (p.get("age_sessions") or 999) <= 5
        }
        assert not ({"double_top", "double_bottom"} <= recent), (r["symbol"], recent)
        assert not (
            {"head_and_shoulders", "inverse_head_and_shoulders"} <= recent
        ), (r["symbol"], recent)
    if not checked:
        pytest.skip("no chartable candidate")


def test_api_exposes_shapes():
    from fastapi.testclient import TestClient

    from app.db import fetch_all
    from app.main import app

    rows = fetch_all(
        "SELECT isin FROM momentum.candidate "
        "WHERE trade_date = (SELECT max(trade_date) FROM momentum.candidate) LIMIT 1"
    )
    if not rows:
        pytest.skip("no candidates")
    body = TestClient(app).get(f"/api/history/{rows[0]['isin']}").json()
    assert "shapes" in body
    assert "trendlines" in body["shapes"] and "patterns" in body["shapes"]
    keys = {s["key"] for s in body["series"]}
    assert {"trendlines", "patterns"} <= keys


# ================================================= shapes added 2026-09-28
def test_ascending_triangle_is_found_and_confirmed_upward():
    """Flat highs, rising lows, then a close through the top. The previous version
    never found one on a real chart: it called a boundary flat only below 0.01% a bar."""
    n = 140
    c = zigzag(
        [(0, 100), (15, 120), (30, 105), (45, 120), (60, 110), (75, 120), (90, 114),
         (105, 120), (115, 130), (n - 1, 131)],
        n,
    )
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S(pattern_max_age=999))
    tri = [p for p in out["patterns"] if p["name"] == "ascending_triangle"]
    assert tri, [p["name"] for p in out["patterns"]]
    assert tri[0]["state"] == "confirmed" and tri[0]["direction"] == "up"


def test_cup_and_handle_is_found():
    n = 130
    c = [0.0] * n
    for k in range(0, 11):
        c[k] = 110 + k
    for k in range(10, 81):
        c[k] = 90 + 30 * ((k - 45) / 35) ** 2
    for k in range(80, 89):
        c[k] = 120 - (k - 80)
    for k in range(88, 100):
        c[k] = 112 + (k - 88) * 0.7
    for k in range(100, n):
        c[k] = 126
    h, lo, cc = ohlc(c)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=S(pattern_max_age=999))
    cups = [p for p in out["patterns"] if p["name"] == "cup_and_handle"]
    assert cups, [p["name"] for p in out["patterns"]]
    assert cups[0]["bias"] == "bullish"
    assert cups[0]["state"] == "confirmed"


def test_kept_shapes_never_stack_on_the_same_stretch():
    """Three zig-zags over one set of pivots was the 'patterns do not work' report:
    kept shapes may not overlap in time beyond pattern_max_overlap."""
    n = 200
    c = zigzag(
        [(0, 90), (25, 120), (45, 100), (70, 120), (95, 100), (120, 120), (150, 100),
         (n - 1, 85)],
        n,
    )
    h, lo, cc = ohlc(c)
    s = S(pattern_max_age=999)
    out = patterns.detect(days(n), h, lo, cc, flat(n, 1000.0), atr=2.0, med_vol=1000.0,
                          settings=s)
    ps = out["patterns"]
    for a in range(len(ps)):
        for b in range(a + 1, len(ps)):
            a0, a1 = ps[a]["from"], ps[a]["to"]
            b0, b1 = ps[b]["from"], ps[b]["to"]
            lo_, hi_ = max(a0, b0), min(a1, b1)
            if lo_ >= hi_:
                continue
            da = (dt.date.fromisoformat(a1) - dt.date.fromisoformat(a0)).days
            db = (dt.date.fromisoformat(b1) - dt.date.fromisoformat(b0)).days
            inter = (dt.date.fromisoformat(hi_) - dt.date.fromisoformat(lo_)).days
            assert inter / max(1, min(da, db)) <= s.pattern_max_overlap + 1e-9, (
                ps[a]["name"], ps[b]["name"])


def test_a_sloping_break_is_judged_at_its_own_bar():
    """A channel's boundary at the break, not at the last bar, decides the break."""
    up = lambda k: 100 + 0.5 * k  # noqa: E731
    lowr = lambda k: 90 + 0.5 * k  # noqa: E731
    closes = [95 + 0.5 * k for k in range(40)] + [200.0] * 5
    st = patterns._resolve_lines(closes, [1.0] * 45, 0, up, lowr, "neutral", 0.5, 1.0, S())
    assert st["state"] in ("confirmed", "failed") and st["break_index"] == 40

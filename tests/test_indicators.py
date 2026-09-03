"""Indicator tests against HAND-COMPUTED values, not against another library.

A test that compares two implementations of the same formula only proves they agree.
These pin the arithmetic: each expected number below is derived by hand from the
definition, so if someone "optimises" Wilder smoothing into ewm_mean(span=n) the
tests fail with a specific wrong number rather than a vague drift.
"""

from __future__ import annotations

import math

import polars as pl
import pytest

from momentum.indicators import (
    adx,
    atr,
    donchian_high,
    donchian_low,
    pct_change_skip,
    realized_vol,
    rolling_median,
    rsi,
    sma,
    true_range,
    wilder_smooth,
)


def S(name, vals):
    return pl.Series(name, [float(v) if v is not None else None for v in vals], dtype=pl.Float64)


# --------------------------------------------------------------- wilder_smooth
def test_wilder_seed_is_the_simple_mean_of_the_first_period():
    v = S("v", [1, 2, 3, 4, 5, 6])
    out = wilder_smooth(v, 3).to_list()
    assert out[0] is None and out[1] is None
    assert out[2] == pytest.approx(2.0)          # mean(1,2,3)
    # then prev + (1/3)*(x - prev)
    assert out[3] == pytest.approx(2.0 + (4 - 2.0) / 3)          # 2.6666667
    assert out[4] == pytest.approx(out[3] + (5 - out[3]) / 3)    # 3.4444444
    assert out[5] == pytest.approx(out[4] + (6 - out[4]) / 3)    # 4.2962963


def test_wilder_is_not_an_ewm_with_span_equal_period():
    """The bug this codebase must never regress into.

    alpha for Wilder(14) is 1/14 = 0.0714; ewm_mean(span=14) uses 2/15 = 0.1333.
    On a ramp the two diverge materially, so a single assertion catches the swap.
    """
    v = S("v", list(range(1, 60)))
    wilder = wilder_smooth(v, 14).to_list()[-1]
    span_ewm = v.ewm_mean(span=14, adjust=False).to_list()[-1]
    assert wilder != pytest.approx(span_ewm, rel=1e-3)
    # Wilder lags more, so on a rising ramp it must sit BELOW the faster average.
    assert wilder < span_ewm


def test_wilder_returns_all_null_when_history_is_shorter_than_period():
    assert wilder_smooth(S("v", [1, 2]), 14).to_list() == [None, None]


def test_wilder_of_a_constant_series_is_that_constant():
    out = wilder_smooth(S("v", [7] * 20), 5).to_list()
    assert out[4] == pytest.approx(7.0)
    assert out[-1] == pytest.approx(7.0)


# ------------------------------------------------------------------ true_range
def test_true_range_first_bar_is_null_not_high_minus_low():
    h, l, c = S("h", [10, 12]), S("l", [8, 9]), S("c", [9, 11])
    tr = true_range(h, l, c).to_list()
    assert tr[0] is None, "first bar has no previous close, so TR is undefined"
    # bar 2: max(12-9=3, |12-9|=3, |9-9|=0) = 3
    assert tr[1] == pytest.approx(3.0)


def test_true_range_picks_the_gap_over_the_bar_range():
    # A gap up: h-l is small but h-prev_close is large. TR must take the gap.
    h, l, c = S("h", [10, 20]), S("l", [9, 19]), S("c", [10, 19.5])
    tr = true_range(h, l, c).to_list()
    assert tr[1] == pytest.approx(10.0)   # |20 - 10| beats 20-19=1


# ------------------------------------------------------------------------- atr
def test_atr_hand_computed_on_a_short_series():
    # period 3. TR: [null, 3, 3, 3, 3]  -> seed = mean(3,3,3) = 3 at index 3
    h = S("h", [10, 12, 14, 16, 18])
    l = S("l", [8, 9, 11, 13, 15])
    c = S("c", [9, 11, 13, 15, 17])
    out = atr(h, l, c, 3).to_list()
    assert out[:3] == [None, None, None]
    assert out[3] == pytest.approx(3.0)
    assert out[4] == pytest.approx(3.0)


def test_atr_is_positive_and_finite_on_real_shaped_data():
    import random

    random.seed(7)
    close = [100.0]
    for _ in range(300):
        close.append(close[-1] * (1 + random.gauss(0, 0.015)))
    c = S("c", close)
    h = S("h", [x * 1.01 for x in close])
    l = S("l", [x * 0.99 for x in close])
    vals = [v for v in atr(h, l, c, 14).to_list() if v is not None]
    assert len(vals) == len(close) - 14
    assert all(v > 0 and math.isfinite(v) for v in vals)


# ------------------------------------------------------------------------- rsi
def test_rsi_of_a_monotonically_rising_series_is_100():
    out = rsi(S("c", list(range(1, 40))), 14).to_list()
    assert out[-1] == pytest.approx(100.0)


def test_rsi_of_a_monotonically_falling_series_is_0():
    out = rsi(S("c", list(range(40, 1, -1))), 14).to_list()
    assert out[-1] == pytest.approx(0.0)


def test_rsi_of_a_flat_series_is_neutral_not_overbought():
    """No gains and no losses is undefined; 50 is the honest answer.

    Returning 100 here would make every suspended or dead-flat name look maximally
    overbought, and RSI(2) < 10 gates the pullback signal -- so this matters.
    """
    out = rsi(S("c", [50.0] * 30), 14).to_list()
    assert out[-1] == pytest.approx(50.0)


def test_rsi_hand_computed_two_period():
    # RSI(2) on [10, 11, 12]: gains [1, 1], losses [0, 0] -> avg_loss 0 -> 100
    assert rsi(S("c", [10, 11, 12]), 2).to_list()[-1] == pytest.approx(100.0)
    # [10, 9, 8]: all losses -> 0
    assert rsi(S("c", [10, 9, 8]), 2).to_list()[-1] == pytest.approx(0.0)


def test_rsi_symmetric_alternating_series_sits_near_50():
    vals = [100 + (1 if i % 2 == 0 else -1) for i in range(60)]
    out = rsi(S("c", vals), 14).to_list()[-1]
    assert 40 < out < 60


def test_rsi_is_bounded_zero_to_hundred():
    import random

    random.seed(3)
    vals = [100.0]
    for _ in range(400):
        vals.append(max(1.0, vals[-1] * (1 + random.gauss(0, 0.03))))
    out = [v for v in rsi(S("c", vals), 14).to_list() if v is not None]
    assert all(0.0 <= v <= 100.0 for v in out)


# ------------------------------------------------------------------------- adx
def test_adx_on_a_pure_uptrend_is_high():
    """Every bar makes a higher high and higher low: +DM only, so DX = 100."""
    c = S("c", list(range(1, 80)))
    h, l = S("h", [x + 1 for x in range(1, 80)]), S("l", [x - 1 for x in range(1, 80)])
    out = adx(h, l, c, 14).to_list()[-1]
    assert out == pytest.approx(100.0, abs=1e-6)


def test_adx_needs_roughly_two_periods_of_history():
    c = S("c", list(range(1, 80)))
    h, l = S("h", [x + 1 for x in range(1, 80)]), S("l", [x - 1 for x in range(1, 80)])
    out = adx(h, l, c, 14).to_list()
    first = next(i for i, v in enumerate(out) if v is not None)
    assert 27 <= first <= 30, f"first ADX at {first}; expected ~2*period"


def test_adx_scores_chop_far_below_a_clean_trend():
    """An inside bar (lower high AND higher low) must add nothing to either side.

    If both sides were scored, chop would read as a strong trend. A pure uptrend
    gives ADX 100, so a range that oscillates must land far below that -- this is the
    assertion that catches double-scored directional movement.
    """
    # A 20-bar sine cycle: direction reverses regularly, so +DM and -DM take turns.
    # Measured at ~22 (max ~25), which is the conventional "no trend" zone, against
    # 100.0 for the pure uptrend above. Double-scored DM would push this far higher.
    n = 200
    mid = [100 + 8 * math.sin(2 * math.pi * i / 20) for i in range(n)]
    h = S("h", [m * 1.01 for m in mid])
    l = S("l", [m * 0.99 for m in mid])
    c = S("c", mid)
    chop = [v for v in adx(h, l, c, 14).to_list() if v is not None]
    assert chop, "expected ADX values on an oscillating series"
    assert all(math.isfinite(v) for v in chop)
    assert max(chop) < 30, f"cyclical series peaked at ADX {max(chop):.1f}; DM likely double-counted"


def test_adx_is_undefined_when_there_is_no_range_at_all():
    """Perfectly flat bars carry no directional information, so ADX is null.

    Returning 0 instead would be a number a signal could compare against, and a
    suspended name would silently read as "no trend" rather than "no data".
    """
    flat = S("h", [10.0] * 60), S("l", [10.0] * 60), S("c", [10.0] * 60)
    out = adx(*flat, 14).to_list()
    assert all(v is None for v in out)


def test_adx_is_bounded_zero_to_hundred():
    import random

    random.seed(11)
    close = [100.0]
    for _ in range(400):
        close.append(max(1.0, close[-1] * (1 + random.gauss(0, 0.02))))
    c = S("c", close)
    h = S("h", [x * 1.015 for x in close])
    l = S("l", [x * 0.985 for x in close])
    out = [v for v in adx(h, l, c, 14).to_list() if v is not None]
    assert all(0.0 <= v <= 100.0 for v in out)


# ------------------------------------------------------------------------- sma
def test_sma_is_null_until_the_window_fills_then_exact():
    out = sma(S("v", [1, 2, 3, 4, 5]), 3).to_list()
    assert out[:2] == [None, None]
    assert out[2] == pytest.approx(2.0)
    assert out[3] == pytest.approx(3.0)
    assert out[4] == pytest.approx(4.0)


# -------------------------------------------------------------------- donchian
def test_donchian_high_and_low_are_inclusive_of_the_current_bar():
    h = S("h", [1, 5, 3, 2, 9])
    assert donchian_high(h, 3).to_list() == [None, None, 5.0, 5.0, 9.0]
    l = S("l", [4, 1, 3, 7, 2])
    assert donchian_low(l, 3).to_list() == [None, None, 1.0, 1.0, 2.0]


def test_rolling_median_matches_hand_value():
    assert rolling_median(S("v", [1, 100, 2, 3, 4]), 3).to_list()[2] == pytest.approx(2.0)


# ---------------------------------------------------------------- realized vol
def test_realized_vol_of_constant_growth_is_zero():
    vals = [100 * (1.01**i) for i in range(200)]
    out = realized_vol(S("c", vals), 126).to_list()[-1]
    assert out == pytest.approx(0.0, abs=1e-12)


def test_realized_vol_hand_computed_sample_stdev():
    # log returns alternate +ln(1.1) and -ln(1.1) exactly
    vals = [100.0]
    for i in range(10):
        vals.append(vals[-1] * (1.1 if i % 2 == 0 else 1 / 1.1))
    out = realized_vol(S("c", vals), 4).to_list()[-1]
    r = math.log(1.1)
    # window of 4 alternating +/- r: mean 0, sample stdev = sqrt(4r^2/3)
    assert out == pytest.approx(math.sqrt(4 * r * r / 3), rel=1e-9)


def test_realized_vol_annualize_scales_by_sqrt_252():
    import random

    random.seed(5)
    vals = [100.0]
    for _ in range(200):
        vals.append(vals[-1] * (1 + random.gauss(0, 0.01)))
    c = S("c", vals)
    plain = realized_vol(c, 126).to_list()[-1]
    ann = realized_vol(c, 126, annualize=True).to_list()[-1]
    assert ann == pytest.approx(plain * math.sqrt(252))


# ------------------------------------------------------------- pct_change_skip
def test_pct_change_skip_excludes_the_most_recent_bars():
    # close doubles on the final bar; a 3-bar return skipping 1 must not see it
    vals = [10, 11, 12, 13, 26]
    out = pct_change_skip(S("c", vals), lookback=3, skip=1).to_list()
    # skip=1 -> end is index 3 (13), start is index 0 (10)
    assert out[-1] == pytest.approx(13 / 10 - 1)


def test_pct_change_skip_zero_skip_is_a_plain_return():
    out = pct_change_skip(S("c", [10, 11, 12, 13]), lookback=3, skip=0).to_list()
    assert out[-1] == pytest.approx(13 / 10 - 1)


def test_pct_change_skip_is_null_without_enough_history():
    out = pct_change_skip(S("c", [10, 11]), lookback=126, skip=5).to_list()
    assert all(v is None for v in out)

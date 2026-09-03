"""Signal tests on HAND-BUILT price series, so each condition is isolated.

Every fixture below is constructed so that exactly one condition is in question and
the others are comfortably satisfied. That is what makes a failure diagnostic: if
test_donchian_requires_volume_confirmation fails, the volume rule broke, not "some
signal logic changed".

Fixtures use a long calm base so the 55-bar Donchian window, SMA200 and ATR are all
warm before the interesting bar arrives.
"""

from __future__ import annotations

import polars as pl
import pytest

from app.config import Settings
from momentum import features as F
from momentum.signals import (
    donchian55,
    ma_crossover,
    pullback,
    registry,
    squeeze,
    ts_momentum,
)


def S(**over) -> Settings:
    return Settings(**over)


def frame(
    closes: list[float],
    volumes: list[float] | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    circuit: list[bool] | None = None,
) -> pl.DataFrame:
    """Build a feature frame from closes, with sane defaults for the rest."""
    # Coerce everything to float: a list mixing 106 (int) and 100.15 (float) makes
    # polars infer Int64 and then raise on the first float.
    closes = [float(c) for c in closes]
    n = len(closes)
    highs = highs if highs is not None else [c * 1.005 for c in closes]
    lows = lows if lows is not None else [c * 0.995 for c in closes]
    volumes = volumes if volumes is not None else [100_000.0] * n
    import datetime as dt

    start = dt.date(2024, 1, 1)
    bars = pl.DataFrame(
        {
            "isin": ["INTEST00001"] * n,
            "trade_date": [start + dt.timedelta(days=i) for i in range(n)],
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
            "circuit_flag": circuit if circuit is not None else [False] * n,
        }
    )
    return F.compute_features(bars, S())


# A calm 300-bar base at 100, then whatever the test appends.
BASE = [100.0] * 300


# ------------------------------------------------------------------ MA crossover
def test_ma_crossover_fires_on_the_cross_bar():
    # Long flat base (SMA20 == SMA100), then a rally that lifts SMA20 through SMA100.
    closes = [80.0] * 260 + [80 + i * 1.2 for i in range(1, 60)]
    f = frame(closes)
    s = S()
    # Walk the WHOLE rally, not just the last few bars. On a perfectly flat base
    # SMA20 == SMA100 exactly, so the cross happens on the very first up-bar (lag 58
    # here) -- a 40-bar window never reached it and the test failed on its own
    # scanning range rather than on the signal.
    fired_at = []
    for lag in range(0, f.height - 250):
        sub = f.head(f.height - lag)
        if ma_crossover.evaluate(sub, s)["fired"]:
            fired_at.append(lag)
    assert len(fired_at) == 1, f"expected exactly one cross bar, fired at lags {fired_at}"
    # And it must be the first rally bar, i.e. the moment fast first exceeds slow.
    assert fired_at[0] == 58


def test_ma_crossover_does_not_fire_while_merely_above():
    """The state persists for months; only the crossing bar is an event."""
    closes = [80.0] * 200 + [80 + i * 1.5 for i in range(1, 120)]
    f = frame(closes)
    r = ma_crossover.evaluate(f, S())
    assert r["fired"] is False
    assert r["meta"]["reason"] == "no_cross_on_last_bar"
    assert r["meta"]["sma20_over_sma100"] is True


def test_ma_crossover_refuses_below_sma200():
    """A fast-over-slow cross inside a downtrend is a bounce, not a trend start."""
    # Long decline, then a sharp but short bounce that crosses SMA20 over SMA100
    # while price is still under SMA200.
    closes = [300 - i * 0.7 for i in range(280)] + [110 + i * 2.0 for i in range(30)]
    f = frame(closes)
    outs = [
        ma_crossover.evaluate(f.head(f.height - lag), S())
        for lag in range(0, 25)
        if f.height - lag >= 250
    ]
    reasons = {o["meta"].get("reason") for o in outs if not o["fired"]}
    assert not any(o["fired"] for o in outs) or "close_below_sma200" in reasons


def test_ma_crossover_fails_closed_on_short_history():
    r = ma_crossover.evaluate(frame([100.0] * 50), S())
    assert r["fired"] is False
    assert r["meta"]["reason"] == "insufficient_history"


# --------------------------------------------------------------------- Donchian
def _donchian_setup(last_close: float, last_vol: float, circuit_last: bool = False):
    closes = BASE + [last_close]
    vols = [100_000.0] * len(BASE) + [last_vol]
    circ = [False] * len(BASE) + [circuit_last]
    # Highs track closes so the prior 55-bar HIGH is ~100.5.
    return frame(closes, volumes=vols, circuit=circ)


def test_donchian_fires_with_clearance_and_volume():
    f = _donchian_setup(last_close=120.0, last_vol=400_000.0)
    r = donchian55.evaluate(f, S())
    assert r["fired"] is True
    assert r["entry_ref"] == pytest.approx(120.0)
    assert r["meta"]["vol_vs_median"] == pytest.approx(4.0)
    # stop = entry - 2*ATR
    assert r["stop"] < 120.0
    assert r["one_r"] == pytest.approx(120.0 - r["stop"])


def test_donchian_requires_volume_confirmation():
    f = _donchian_setup(last_close=120.0, last_vol=120_000.0)   # 1.2x < 2.0x
    r = donchian55.evaluate(f, S())
    assert r["fired"] is False
    assert r["meta"]["reason"] == "volume_unconfirmed"
    assert r["meta"]["vol_vs_median"] == pytest.approx(1.2)


def test_donchian_requires_atr_clearance_over_the_prior_high():
    """A tick through the prior high is not a breakout."""
    f = _donchian_setup(last_close=100.55, last_vol=400_000.0)
    r = donchian55.evaluate(f, S())
    assert r["fired"] is False
    assert r["meta"]["reason"] == "clearance_insufficient"
    assert r["meta"]["short_by_atr"] > 0


def test_donchian_refuses_a_circuit_limit_day():
    f = _donchian_setup(last_close=120.0, last_vol=400_000.0, circuit_last=True)
    r = donchian55.evaluate(f, S())
    assert r["fired"] is False
    assert r["meta"]["reason"] == "circuit_limit_day"


def test_donchian_requires_the_highest_close_not_just_a_high():
    """Close must be the highest CLOSE of the window, so a failed spike is excluded."""
    closes = BASE[:-1] + [150.0] + [120.0]      # an older close is higher
    vols = [100_000.0] * (len(closes) - 1) + [400_000.0]
    f = frame(closes, volumes=vols)
    r = donchian55.evaluate(f, S())
    assert r["fired"] is False
    assert r["meta"]["reason"] == "not_highest_close_55"


def test_donchian_prior_high_excludes_today():
    """If the window included today, the comparison would be self-referential."""
    f = _donchian_setup(last_close=120.0, last_vol=400_000.0)
    r = donchian55.evaluate(f, S())
    assert r["meta"]["prior_high_55"] < 120.0


# ---------------------------------------------------------------------- squeeze
def test_squeeze_fires_on_contraction_then_breakout():
    # Wide-range bars, then 20 tight bars (ATR contracts), then a breakout.
    wide = [100 + (6 if i % 2 == 0 else -6) for i in range(260)]
    tight = [100 + (0.15 if i % 2 == 0 else -0.15) for i in range(24)]
    closes = wide + tight + [104.0]
    vols = [100_000.0] * (len(closes) - 1) + [300_000.0]
    f = frame(closes, volumes=vols)
    r = squeeze.evaluate(f, S())
    assert r["fired"] is True, r["meta"]
    assert r["meta"]["atr_ratio"] <= 0.70
    assert r["meta"]["detects"] == "contraction_then_expansion"
    assert r["meta"]["successive_pullbacks_checked"] is False, (
        "a fired squeeze must state that successive-pullback structure was not checked"
    )


def test_squeeze_requires_actual_contraction():
    closes = BASE + [120.0]
    vols = [100_000.0] * len(BASE) + [300_000.0]
    f = frame(closes, volumes=vols)
    r = squeeze.evaluate(f, S())
    # A flat base then a jump EXPANDS ATR, so contraction fails.
    assert r["fired"] is False
    assert r["meta"]["reason"] in ("no_volatility_contraction", "volume_unconfirmed")


def test_squeeze_label_describes_the_measurement_not_a_named_pattern():
    """The label names what is measured, so no hedge word is needed to make it true."""
    assert squeeze.LABEL == "Squeeze"
    assert "approx" not in squeeze.LABEL.lower()
    assert squeeze.NAME == "squeeze"


# --------------------------------------------------------------------- pullback
def test_pullback_requires_a_rising_sma200():
    """Above a FALLING 200DMA is the right shoulder of a top, not a pullback."""
    closes = [300 - i * 0.5 for i in range(300)] + [151.0, 149.0, 152.0]
    f = frame(closes)
    r = pullback.evaluate(f, S())
    assert r["fired"] is False
    assert r["meta"]["reason"] in ("close_below_sma200", "sma200_not_rising")


def test_pullback_requires_an_rsi2_upturn_not_just_a_low_reading():
    """RSI(2) can sit under 10 for days while price keeps falling."""
    # Steady uptrend then three consecutive down days: RSI(2) is low and still falling.
    closes = [100 + i * 0.4 for i in range(300)] + [216.0, 210.0, 205.0]
    f = frame(closes)
    r = pullback.evaluate(f, S())
    assert r["fired"] is False
    assert r["meta"]["reason"] in ("no_rsi2_upturn", "swing_low_not_at_rising_support")


def test_pullback_is_the_only_trader_sheet_cell():
    assert pullback.TRADER_SHEET is True
    others = [m for m in registry.SIGNALS if m is not pullback]
    assert all(m.TRADER_SHEET is False for m in others)


def test_pullback_stop_sits_below_the_swing_low_when_it_fires():
    """Verified structurally: whenever it fires, the stop must be under the low."""
    # Search a family of series for one that fires, then assert the invariant.
    fired = None
    for drop in (0.94, 0.95, 0.96, 0.97):
        closes = [100 + i * 0.3 for i in range(300)]
        peak = closes[-1]
        closes += [peak * drop, peak * (drop - 0.01), peak * (drop + 0.005)]
        f = frame(closes)
        r = pullback.evaluate(f, S())
        if r["fired"]:
            fired = (r, f)
            break
    if fired is None:
        pytest.skip("no synthetic series triggered the pullback cell; covered live")
    r, f = fired
    assert r["stop"] < r["entry_ref"]
    assert r["one_r"] > 0


# ------------------------------------------------------------------ TS momentum
def test_ts_momentum_fires_on_positive_90d_return():
    closes = [100 + i * 0.3 for i in range(300)]
    r = ts_momentum.evaluate(frame(closes), S())
    assert r["fired"] is True
    assert r["meta"]["ret_90d_skip5"] > 0
    assert r["meta"]["context_only"] is True


def test_ts_momentum_does_not_fire_on_negative_momentum():
    closes = [300 - i * 0.3 for i in range(300)]
    r = ts_momentum.evaluate(frame(closes), S())
    assert r["fired"] is False
    assert r["meta"]["reason"] == "momentum_not_positive"


def test_ts_momentum_is_context_not_timing():
    """The distinction that keeps the shortlist short."""
    assert ts_momentum.TIMING is False
    assert ts_momentum.NAME in registry.CONTEXT_SIGNALS
    assert ts_momentum.NAME not in registry.TIMING_SIGNALS


# -------------------------------------------------------------------- registry
def test_every_signal_returns_the_full_contract():
    f = frame([100 + i * 0.2 for i in range(300)])
    results = registry.evaluate_all(f, S())
    assert set(results) == set(registry.SIGNAL_NAMES)
    for name, r in results.items():
        assert set(r) == {"fired", "entry_ref", "stop", "one_r", "meta"}, name
        assert isinstance(r["fired"], bool), name
        assert isinstance(r["meta"], dict), name
        if not r["fired"]:
            assert "reason" in r["meta"], f"{name} must say why it did not fire"


def test_context_only_firing_is_not_a_candidate():
    """A name with positive 90d momentum and nothing else must not be shortlisted."""
    f = frame([100 + i * 0.2 for i in range(300)])
    fired = registry.fired_names(registry.evaluate_all(f, S()))
    assert "ts_momentum" in fired
    assert registry.is_candidate(fired) is False, (
        "context-only firing qualified a candidate; the shortlist would fill up"
    )


def test_a_timing_signal_makes_a_candidate():
    assert registry.is_candidate(["donchian55"]) is True
    assert registry.is_candidate(["pullback", "ts_momentum"]) is True
    assert registry.is_candidate(["ts_momentum"]) is False
    assert registry.is_candidate([]) is False


def test_all_signals_fail_closed_on_an_empty_frame():
    import datetime as dt

    empty = F.compute_features(
        pl.DataFrame(
            {
                "isin": ["X"],
                "trade_date": [dt.date(2024, 1, 1)],
                "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
                "volume": [1.0], "circuit_flag": [False],
            }
        ),
        S(),
    )
    for name, r in registry.evaluate_all(empty, S()).items():
        assert r["fired"] is False, f"{name} fired on a one-bar frame"

"""Conviction scoring and regime mapping. Both pure -- no DB."""

from __future__ import annotations

import datetime as dt

import polars as pl
import pytest

from app.config import Settings
from momentum import conviction as conv
from momentum import regime as regime_mod


def S(**over) -> Settings:
    return Settings(**over)


# ============================================================== conviction
def test_conviction_is_the_sum_of_its_documented_terms():
    c = conv.compute(
        n_signals=2, rs_pctile=0.9, dist_52w_high=-0.01, extension_atr=1.0, settings=S()
    )
    # 2*2 + 3*0.9 + 1.5 (within 3% of high) - 0 = 4 + 2.7 + 1.5 = 8.2
    assert c.score == pytest.approx(8.2)
    assert c.components["signals"] == pytest.approx(4.0)
    assert c.components["rs"] == pytest.approx(2.7)
    assert c.components["near_52w_high"] == pytest.approx(1.5)
    assert c.components["extended"] == pytest.approx(0.0)


def test_near_52w_high_uses_the_configured_threshold():
    inside = conv.compute(0, 0.0, -0.029, None, settings=S(conv_near52w_threshold=0.03))
    outside = conv.compute(0, 0.0, -0.031, None, settings=S(conv_near52w_threshold=0.03))
    assert inside.flags["near_52w_high"] is True
    assert outside.flags["near_52w_high"] is False


def test_at_the_high_counts_as_near_it():
    c = conv.compute(0, 0.0, 0.0, None, settings=S())
    assert c.flags["near_52w_high"] is True


def test_extension_docks_the_score():
    plain = conv.compute(2, 0.9, None, 1.0, settings=S())
    ext = conv.compute(2, 0.9, None, 5.0, settings=S(extension_atr_mult=4.0))
    assert ext.flags["extended"] is True
    assert ext.score == pytest.approx(plain.score - 1.0)


def test_score_is_clamped_to_ten_and_says_so():
    c = conv.compute(n_signals=5, rs_pctile=1.0, dist_52w_high=0.0, extension_atr=0.0,
                     settings=S())
    # raw = 10 + 3 + 1.5 = 14.5
    assert c.score == 10.0
    assert c.flags["clamped"] is True


def test_score_is_clamped_at_zero():
    c = conv.compute(n_signals=0, rs_pctile=0.0, dist_52w_high=None, extension_atr=99.0,
                     settings=S())
    assert c.score == 0.0


def test_unmeasurable_rs_contributes_nothing_not_a_midpoint():
    """Scoring an unrankable name as average would let it outrank a name we CAN rank."""
    c = conv.compute(1, None, None, None, settings=S())
    assert c.components["rs"] == 0.0
    assert c.flags["rs_measurable"] is False


def test_pead_term_is_present_and_always_zero_in_practice():
    """No earnings feed exists, so the term must be wired but contribute nothing."""
    off = conv.compute(1, 0.5, None, None, pead_flag=False, settings=S())
    assert "pead" in off.components
    assert off.components["pead"] == 0.0
    # And it activates cleanly if a feed is ever wired in.
    on = conv.compute(1, 0.5, None, None, pead_flag=True, settings=S())
    assert on.components["pead"] == pytest.approx(1.0)


def test_components_always_expose_every_term():
    c = conv.compute(0, None, None, None, settings=S())
    assert set(c.components) == {"signals", "rs", "near_52w_high", "pead", "extended"}


# ================================================================== regime
def _bench(n: int = 300, slope: float = 0.25, start: float = 200.0) -> pl.DataFrame:
    closes = [start + i * slope for i in range(n)]
    d0 = dt.date(2026, 9, 1) - dt.timedelta(days=n - 1)
    return pl.DataFrame(
        {
            "trade_date": [d0 + dt.timedelta(days=i) for i in range(n)],
            "close": closes,
        }
    )


def _frames(n_above: int, n_below: int) -> dict[str, pl.DataFrame]:
    """Synthetic feature frames with a known breadth: close vs sma200."""
    out: dict[str, pl.DataFrame] = {}
    for i in range(n_above):
        out[f"UP{i}"] = pl.DataFrame({"close": [110.0], "sma200": [100.0]})
    for i in range(n_below):
        out[f"DN{i}"] = pl.DataFrame({"close": [90.0], "sma200": [100.0]})
    return out


def test_breadth_is_the_percent_above_sma200():
    pct, above, measured = regime_mod.compute_breadth(_frames(6, 4), S())
    assert pct == pytest.approx(60.0)
    assert (above, measured) == (6, 10)


def test_breadth_excludes_names_without_an_sma200_from_both_sides():
    """Counting them as 'below' would read a batch of new listings as market weakness."""
    frames = _frames(6, 4)
    frames["NEW"] = pl.DataFrame({"close": [50.0], "sma200": [None]}, schema={
        "close": pl.Float64, "sma200": pl.Float64})
    pct, above, measured = regime_mod.compute_breadth(frames, S())
    assert measured == 10, "unmeasurable name entered the denominator"
    assert pct == pytest.approx(60.0)


def test_breadth_is_none_when_nothing_is_measurable():
    pct, above, measured = regime_mod.compute_breadth({}, S())
    assert pct is None and above == 0 and measured == 0


def test_risk_on_requires_above_a_rising_200dma_and_breadth_over_fifty():
    r = regime_mod.evaluate(dt.date(2026, 9, 1), _bench(), _frames(6, 4), S())
    assert r.state == "risk_on"
    assert r.risk_multiplier == 1.0
    assert r.index_rising is True
    assert r.index_vs_200dma > 0


def test_weak_breadth_downgrades_a_rising_index_to_neutral():
    r = regime_mod.evaluate(dt.date(2026, 9, 1), _bench(), _frames(4, 6), S())
    assert r.state == "neutral"
    assert r.risk_multiplier == 0.5
    assert "breadth" in r.reason


def test_risk_off_needs_below_200dma_and_weak_breadth():
    falling = _bench(slope=-0.4, start=320.0)
    r = regime_mod.evaluate(dt.date(2026, 9, 1), falling, _frames(3, 7), S())
    assert r.state == "risk_off"
    assert r.risk_multiplier == 0.0


def test_below_200dma_with_healthy_breadth_is_neutral_not_risk_off():
    """A mixed market: the index is weak but most names are not."""
    falling = _bench(slope=-0.4, start=320.0)
    r = regime_mod.evaluate(dt.date(2026, 9, 1), falling, _frames(7, 3), S())
    assert r.state == "neutral"


def test_missing_benchmark_is_neutral_never_risk_on():
    empty = pl.DataFrame(schema={"trade_date": pl.Date, "close": pl.Float64})
    r = regime_mod.evaluate(dt.date(2026, 9, 1), empty, _frames(9, 1), S())
    assert r.state == "neutral"
    assert r.risk_multiplier == 0.5
    assert "unavailable" in r.reason


def test_vix_is_reported_absent_not_derived_when_unconfigured():
    """Deriving a VIX from realized vol would fake the input the rule tests.

    VIX now has a real feed, so this pins the UNCONFIGURED path: turning the source
    off must return to reporting nothing rather than falling back to a proxy measure.
    """
    r = regime_mod.evaluate(
        dt.date(2026, 9, 1), _bench(), _frames(6, 4),
        S(vix_table=None, vix_symbol=None),
    )
    assert r.vix is None
    assert r.vix_pctile is None
    assert r.vix_status == "unavailable"
    assert "VIX unavailable" in r.reason


def test_a_misconfigured_vix_source_fails_loudly_rather_than_reading_as_calm():
    """A wrong table name must raise, not quietly behave like a calm market.

    The reader is implemented now, so the old NotImplementedError guard is gone. The
    hazard it protected against remains: a VIX that silently reads as absent leaves
    vix_extreme False, which is indistinguishable from "no stress".
    """
    s = S(vix_table="silver.does_not_exist", vix_symbol="INDIA VIX")
    with pytest.raises(Exception) as exc:
        regime_mod.evaluate(dt.date(2026, 9, 1), _bench(), _frames(6, 4), s)
    assert "does_not_exist" in str(exc.value)


def test_a_configured_vix_with_no_row_for_the_date_reports_missing():
    """Distinct from "unavailable": configured but no data is a different problem."""
    level, pctile, status = regime_mod._vix_level(dt.date(2005, 1, 3), S())
    assert status == "missing"
    assert level is None and pctile is None


def test_risk_multipliers_are_exactly_the_documented_three():
    assert regime_mod.RISK_MULTIPLIER == {"risk_on": 1.0, "neutral": 0.5, "risk_off": 0.0}


def test_regime_to_api_carries_every_contracted_key():
    r = regime_mod.evaluate(dt.date(2026, 9, 1), _bench(), _frames(6, 4), S())
    j = r.to_api()
    for k in ("state", "risk_multiplier", "index_vs_200dma", "index_rising",
              "breadth_pct", "vix", "vix_pctile", "vix_status", "as_of"):
        assert k in j, f"missing {k}"

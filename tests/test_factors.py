"""Factor-exposure math on synthetic data with known answers. No database."""

from __future__ import annotations

import numpy as np
import pytest

from momentum import factors as fx


def test_standardise_cap_weighted_mean_is_zero_equal_weighted_std_is_one():
    rng = np.random.default_rng(0)
    x = rng.normal(size=500)
    w = rng.uniform(1, 100, size=500)
    z = fx.standardise(x, w)
    assert abs(np.sum(w * z) / w.sum()) < 1e-9          # the cap-weighted market is 0
    assert z.std() == pytest.approx(1.0, abs=1e-9)


def test_standardise_keeps_nan_as_nan_and_never_zero_fills():
    x = np.array([1.0, 2.0, np.nan, 4.0, 5.0])
    z = fx.standardise(x)
    assert np.isnan(z[2])
    assert np.isfinite(z[[0, 1, 3, 4]]).all()


def test_standardise_tames_a_wild_outlier():
    x = np.concatenate([np.random.default_rng(1).normal(size=999), [1e6]])
    z = fx.standardise(x)
    assert np.nanmax(np.abs(z)) < 4.0


def test_composite_averages_the_components_a_name_has():
    a = np.array([1.0, -1.0, np.nan, 0.5, -0.5, 2.0])
    b = np.array([1.0, np.nan, np.nan, 0.5, -0.5, -2.0])
    c = fx.composite([a, b])
    assert np.isnan(c[2])                                 # no component, no exposure
    assert np.isfinite(c[1])                              # one component is enough
    assert c[0] > c[3] > c[4]


def test_market_model_recovers_beta_including_the_lagged_part():
    rng = np.random.default_rng(2)
    T = 252
    m = rng.normal(0, 0.01, T)
    m_lag = np.concatenate([[0.0], m[:-1]])
    # Stock A: beta 1.5 all on the day. Stock B: 0.6 same-day + 0.6 a day late, the
    # non-synchronous small cap whose plain daily beta would read ~0.6.
    a = 1.5 * m + rng.normal(0, 0.005, T)
    b = 0.6 * m + 0.6 * m_lag + rng.normal(0, 0.005, T)
    beta, rvol, E = fx.market_model(np.column_stack([a, b]), m, halflife=63, min_obs=126)
    assert beta[0] == pytest.approx(1.5, abs=0.1)
    assert beta[1] == pytest.approx(1.2, abs=0.15)
    assert rvol[0] == pytest.approx(0.005 * np.sqrt(252), rel=0.2)
    assert np.nanstd(E[:, 0]) < 0.0065                    # the market is taken out


def test_market_model_needs_min_obs():
    m = np.random.default_rng(3).normal(0, 0.01, 200)
    r = np.full(200, np.nan)
    r[-50:] = m[-50:]
    beta, rvol, _ = fx.market_model(r[:, None], m, halflife=63, min_obs=126)
    assert np.isnan(beta[0]) and np.isnan(rvol[0])


def test_neutralise_removes_the_common_peer_move():
    E = np.array([[0.02, 0.02, 0.05], [0.01, 0.03, -0.01]])
    out = fx.neutralise(E, ["bank", "bank", "it"], np.array([1.0, 1.0, 1.0]))
    assert out[0, 0] == pytest.approx(0.0) and out[0, 1] == pytest.approx(0.0)
    assert out[1, 0] == pytest.approx(-0.01) and out[1, 1] == pytest.approx(0.01)
    assert out[0, 2] == pytest.approx(0.0)                # a lone name has no own move


def test_window_sum_requires_most_of_the_window():
    E = np.full((10, 2), 0.01)
    E[-5:-1, 1] = np.nan                                  # 4 of the last 5 missing
    s = fx.window_sum(E, 5)
    assert s[0] == pytest.approx(0.05)
    assert np.isnan(s[1])


def test_rms_scale_is_centred_on_zero_return_not_the_mean():
    x = np.full(100, 0.05)                                # everyone up 5% idiosyncratically
    z = fx.rms_scale(x)
    assert np.allclose(z, 1.0)                            # not 0: centre is zero return


def test_midcap_scores_the_middle_above_both_ends():
    size = np.linspace(-2.5, 2.5, 101)
    mc = fx.midcap(size, np.ones_like(size), centre=0.0)
    mid, small, large = mc[50], mc[5], mc[95]
    assert mid > small and mid > large


def test_factor_keys_match_the_table_columns():
    root = fx.__file__.rsplit("momentum", 1)[0] + "migrations/"
    text = "".join(open(root + f, encoding="utf-8").read()
                   for f in ("014_factor_exposure.sql", "016_factor_mac3.sql"))
    for k in fx.KEYS:
        assert f"f_{k} " in text, k


def test_bloomberg_views_are_in_terminal_order_and_all_exist():
    # Read off TLTS on 2026-10-22 (GCSL IN): Style Summary and PORT MAC3, top to bottom.
    labels = {k: lab for k, lab, *_ in fx.FACTORS}
    assert [labels[k] for k in fx.VIEWS["summary"]] == [
        "Size", "Momentum", "Quality", "Value", "Volatility", "Growth", "Dividend Yield",
        "30D Idiosync Ret"]
    assert [labels[k] for k in fx.VIEWS["mac3"]] == [
        "Size", "Mid Cap", "Momentum", "Long-Term Reversal", "Profitability", "Leverage",
        "Variability", "Valuation", "Earnings Yield", "Beta", "Residual Volatility",
        "Growth", "Dividend Yield", "Liquidity"]


def test_history_range_is_min_median_max_and_needs_five_points():
    assert fx.history_range([0.1, 0.2, None, 0.3]) is None
    r = fx.history_range([-1.0, 0.5, 0.0, 2.0, 1.0, None])
    assert r == {"min": -1.0, "median": 0.5, "max": 2.0, "n": 5}
    assert fx.history_range([1, 2, 3, 4, 5, 6])["median"] == 3.5


def test_midcap_centre_is_the_sebi_band():
    mcap = np.arange(1000, 0, -1, dtype=float)            # rank 1 is the largest
    size = np.log(mcap)
    c = fx.midcap_centre(size, mcap)
    assert c == pytest.approx(np.mean(size[100:250]))
    mc = fx.midcap(size, np.ones_like(size), c)
    assert int(np.nanargmax(mc)) in range(100, 250)


def test_size_keeps_the_mega_caps_apart():
    # The robust clip must not flatten the top of a well-behaved descriptor.
    mcap = np.exp(np.random.default_rng(4).normal(8, 1.5, 2000))
    z = fx.standardise(np.log(mcap), mcap)
    top = np.sort(z)[-16:]
    assert len(np.unique(np.round(top, 6))) == 16


def test_last_within_takes_the_latest_close_inside_the_tolerance():
    C = np.array([[1.0, 5.0], [2.0, np.nan], [np.nan, np.nan], [np.nan, np.nan]])
    # col 0 last traded two rows back: found. col 1 last traded 3 rows back, outside lim=2.
    got = fx._last_within(C, 3, lim=2)
    assert got[0] == 2.0 and np.isnan(got[1])
    assert np.isnan(fx._last_within(C, -1)).all()      # before the calendar starts

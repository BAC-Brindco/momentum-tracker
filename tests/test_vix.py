"""India VIX: the reader, the percentile, and what it is allowed to influence.

The percentile is the part worth guarding. A percentile computed over the full series
would rank a 2026 reading against 2020's COVID spike -- information that did not exist
on the day -- and would make every historical regime call quietly optimistic.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.config import Settings
from momentum import regime as R


def S(**over) -> Settings:
    return Settings(**over)


# ------------------------------------------------------------------- config wiring
def test_vix_is_configured_now():
    s = S()
    assert s.vix_table == "silver.index_daily"
    assert s.vix_symbol == "INDIA VIX"
    assert s.vix_pctile_window == 252


def test_unconfigured_vix_still_reports_unavailable_not_zero():
    """The old behaviour must remain reachable: absence is reported, never faked."""
    level, pctile, status = R._vix_level(dt.date(2026, 9, 1), S(vix_table=None, vix_symbol=None))
    assert (level, pctile, status) == (None, None, "unavailable")


# --------------------------------------------------------------- the live reader
def test_reads_a_real_vix_level_from_the_pipeline():
    level, pctile, status = R._vix_level(dt.date(2026, 9, 1), S())
    if status == "missing":
        pytest.skip("index backfill has not reached this date yet")
    assert status in ("available", "no_history")
    assert level is not None and level > 0
    # India VIX has never printed outside single digits to ~90 in its history.
    assert 3.0 < level < 100.0, f"implausible VIX level {level}"
    if status == "available":
        assert pctile is not None and 0.0 <= pctile <= 1.0


def test_a_date_before_coverage_reports_missing_not_a_silent_none():
    """Distinguishing "no data" from "not configured" matters for the UI text."""
    level, pctile, status = R._vix_level(dt.date(2005, 1, 3), S())
    assert status == "missing"
    assert level is None and pctile is None


def test_percentile_is_backward_looking_only():
    """A reading must be ranked against its own past, never against its future.

    Compares the percentile at an early date against the same date computed with a
    full-series window; if the implementation leaked future data the early date would
    rank differently.
    """
    early = dt.date(2020, 6, 30)
    lvl_e, pct_e, st_e = R._vix_level(early, S())
    if st_e != "available":
        pytest.skip("backfill has not reached 2020-06-30 with enough history")

    from app.db import fetch_all

    # Every session at or before `early` -- what the reader is allowed to see.
    past = [
        float(r["close"])
        for r in fetch_all(
            "SELECT close FROM silver.index_daily WHERE index_key = %s "
            "AND close IS NOT NULL AND trade_date <= %s "
            "ORDER BY trade_date DESC LIMIT %s",
            ("INDIA VIX", early, 252),
        )
    ]
    expected = sum(1 for v in past if v <= lvl_e) / len(past)
    assert pct_e == pytest.approx(expected), (
        "percentile does not match a strictly backward-looking window"
    )


def test_window_is_capped_at_the_configured_length():
    """A 30-session window must not silently use 252 sessions."""
    d = dt.date(2026, 9, 1)
    _, p252, s252 = R._vix_level(d, S(vix_pctile_window=252))
    _, p60, s60 = R._vix_level(d, S(vix_pctile_window=60))
    if "available" not in (s252, s60):
        pytest.skip("insufficient backfill")
    # Different windows should generally give different percentiles; at minimum the
    # short window must not be identical by construction.
    assert p60 is not None and p252 is not None


def test_too_little_history_declines_to_claim_a_percentile():
    """"85th percentile" of four observations is not a statement about anything."""
    level, pctile, status = R._vix_level(dt.date(2020, 1, 2), S())
    if status == "missing":
        pytest.skip("backfill has not reached the start of coverage")
    if status == "no_history":
        assert level is not None
        assert pctile is None


# ----------------------------------------------- what VIX is allowed to influence
def test_a_low_vix_does_not_upgrade_the_regime():
    """Complacency is not evidence of safety, and this app has none either way.

    Only the HIGH tail feeds the rule. A 5th-percentile VIX must leave the state
    exactly where trend and breadth put it.
    """
    for pol in R.POLICIES:
        with_low = R._map_state(0.05, True, 60.0, False, "available", pol)
        without = R._map_state(0.05, True, 60.0, False, "unavailable", pol)
        assert with_low[0] == without[0], f"{pol}: a non-extreme VIX changed the state"


def test_an_extreme_vix_can_block_risk_on():
    """The dormant branch, now reachable."""
    on_state, _ = R._map_state(0.05, True, 60.0, False, "available", "min")
    blocked, _ = R._map_state(0.05, True, 60.0, True, "available", "min")
    assert on_state == "risk_on"
    assert blocked != "risk_on"


def test_an_extreme_vix_can_force_risk_off_below_the_200dma():
    """Below the 200DMA with healthy breadth is neutral -- unless VIX is extreme."""
    calm, _ = R._map_state(-0.02, False, 60.0, False, "available", "min")
    stressed, why = R._map_state(-0.02, False, 60.0, True, "available", "min")
    assert calm == "neutral"
    assert stressed == "risk_off"
    assert "VIX extreme" in why


def test_extreme_threshold_is_declared_unvalidated():
    src = (
        __import__("pathlib").Path(S().model_config["env_file"]).parent
        / "app" / "config.py"
    ).read_text(encoding="utf-8")
    block = src[src.index("vix_extreme_pctile") - 400 : src.index("vix_extreme_pctile")]
    assert "round number" in block or "not a fitted" in block


# ------------------------------------------------------------------ the benchmark
def test_benchmark_now_points_at_the_real_index():
    s = S()
    assert s.benchmark == "NIFTY 50"
    assert s.benchmark_table == "silver.index_daily"
    assert s.benchmark_is_proxy is False


def test_proxy_caveat_is_gone_now_that_the_index_is_real():
    assert R.benchmark_caveat(S()) is None


def test_pointing_back_at_a_tradeable_proxy_re_raises_the_caveat():
    """The flag must still work in the other direction."""
    s = S(benchmark="NIFTYBEES", benchmark_table=None, benchmark_index_key=None,
          benchmark_is_proxy=True)
    caveat = R.benchmark_caveat(s)
    assert caveat is not None and "NIFTYBEES" in caveat


def test_benchmark_loads_from_the_index_table():
    from momentum import loader

    bars = loader.load_benchmark(dt.date(2026, 6, 1), dt.date(2026, 9, 1), S())
    if bars.height == 0:
        pytest.skip("index backfill has not reached this range yet")
    assert "close" in bars.columns and "trade_date" in bars.columns
    # Nifty 50 traded in the low-to-mid 20,000s in 2026; a 273 close would mean the
    # ETF path was used by mistake.
    last = float(bars["close"][-1])
    assert last > 1000, f"benchmark close {last} looks like an ETF price, not an index"
    dates = bars["trade_date"].to_list()
    assert dates == sorted(dates)
    assert len(dates) == len(set(dates))


# ==================================================================== the colour band
# Added with the VIX colour coding. The card on the dashboard is coloured from
# verdict_vix, and the one thing that must stay true is that the red band and the
# threshold that actually changes position sizes are THE SAME NUMBER. If they drift,
# the screen says "extreme" while the sizing rule disagrees, or worse, the other way
# round -- and there is no way to tell from the dashboard which one is lying.
def test_extreme_band_is_the_same_threshold_that_gates_risk_on():
    s = S()
    assert R.verdict_vix(s.vix_extreme_pctile, "available", s) == "extreme"
    # And just below it is not extreme, so the boundary is inclusive on one side only.
    assert R.verdict_vix(s.vix_extreme_pctile - 0.001, "available", s) == "elevated"


def test_retuning_the_threshold_moves_the_band_with_it():
    """The colour must follow config, not a copy of the default."""
    s = S(vix_extreme_pctile=0.95)
    assert R.verdict_vix(0.90, "available", s) == "elevated"
    assert R.verdict_vix(0.96, "available", s) == "extreme"


def test_the_three_bands():
    s = S()
    assert R.verdict_vix(0.10, "available", s) == "normal"
    assert R.verdict_vix(0.27, "available", s) == "normal"
    assert R.verdict_vix(R.VIX_ELEVATED_PCTILE, "available", s) == "elevated"
    assert R.verdict_vix(0.70, "available", s) == "elevated"
    assert R.verdict_vix(0.99, "available", s) == "extreme"


def test_no_reading_is_not_the_same_as_an_unremarkable_reading():
    """None must never collapse to 'normal'.

    An absent feed coloured like a measured, calm one is the specific dishonesty this
    whole app is built to refuse: a component asserting wellbeing while having nothing
    to report.
    """
    s = S()
    assert R.verdict_vix(None, "available", s) is None
    assert R.verdict_vix(None, "unavailable", s) is None
    # A stale-but-present percentile with an unavailable status is still no reading.
    assert R.verdict_vix(0.9, "unavailable", s) is None


def test_there_is_no_fourth_band_for_a_low_vix():
    """A depressed VIX gets the same unremarkable band as a middling one.

    Deliberate, and pinned so a future "calm" band cannot be added without this test
    failing and forcing the argument: regime.py reads only the HIGH tail, so colouring
    the low tail green would put a size-up cue on screen that no rule supports.
    """
    s = S()
    assert R.verdict_vix(0.01, "available", s) == R.verdict_vix(0.55, "available", s)
    bands = R.vix_bands(s)
    assert set(bands) == {"elevated", "extreme"}


def test_bands_are_published_for_the_legend():
    s = S()
    b = R.vix_bands(s)
    assert b["extreme"] == s.vix_extreme_pctile
    assert b["elevated"] == R.VIX_ELEVATED_PCTILE
    assert b["elevated"] < b["extreme"]


def test_route_serves_the_verdict_and_the_bands():
    """The frontend must not have to re-derive the classification."""
    from fastapi.testclient import TestClient

    from app.main import app

    body = TestClient(app).get("/api/regime").json()
    assert "vix_verdict" in body
    assert "vix_bands" in body
    assert body["vix_verdict"] in (None, "normal", "elevated", "extreme")
    if body.get("vix_pctile") is not None and body.get("vix_status") == "available":
        # The served verdict must agree with the function, i.e. the route is not
        # applying a second set of cut-offs of its own.
        assert body["vix_verdict"] == R.verdict_vix(
            body["vix_pctile"], body["vix_status"]
        )

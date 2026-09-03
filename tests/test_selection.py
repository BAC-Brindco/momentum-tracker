"""Cross-sectional selection: percentiles, ties, sector ranking, extension."""

from __future__ import annotations

import pytest

from app.config import Settings
from momentum import selection


def sc(**scores) -> dict[str, dict]:
    return {k: {"rs_score": v} for k, v in scores.items()}


# ------------------------------------------------------------------ percentiles
def test_strongest_is_one_and_weakest_is_zero():
    out = selection.add_percentiles(sc(A=1.0, B=2.0, C=3.0))
    assert out["C"]["rs_pctile"] == pytest.approx(1.0)
    assert out["A"]["rs_pctile"] == pytest.approx(0.0)
    assert out["B"]["rs_pctile"] == pytest.approx(0.5)


def test_ties_receive_the_same_percentile():
    """Equal momentum must produce equal rank.

    Regression guard for a real bug: two securities with byte-identical price series
    were assigned 0.333 and 0.667 because percentiles came from sorted position, so
    a 0.5 cutoff shortlisted one and dropped the other for no reason in the data.
    """
    out = selection.add_percentiles(sc(WORST=-1.0, TIED_A=5.0, TIED_B=5.0, BEST=9.0))
    assert out["TIED_A"]["rs_pctile"] == out["TIED_B"]["rs_pctile"]
    # positions 1 and 2 of 0..3 -> average 1.5 -> 1.5/3 = 0.5
    assert out["TIED_A"]["rs_pctile"] == pytest.approx(0.5)


def test_percentiles_are_independent_of_input_order():
    a = selection.add_percentiles(sc(X=1.0, Y=1.0, Z=3.0))
    b = selection.add_percentiles(sc(Z=3.0, Y=1.0, X=1.0))
    assert a["X"]["rs_pctile"] == b["X"]["rs_pctile"]
    assert a["Y"]["rs_pctile"] == b["Y"]["rs_pctile"]


def test_all_tied_gives_everyone_the_midpoint():
    out = selection.add_percentiles(sc(A=2.0, B=2.0, C=2.0))
    vals = {v["rs_pctile"] for v in out.values()}
    assert len(vals) == 1
    assert vals.pop() == pytest.approx(0.5)


def test_unmeasurable_rs_is_none_not_last():
    """We do not know an unmeasurable name is weak, only that we cannot rank it."""
    scores = {"A": {"rs_score": 1.0}, "B": {"rs_score": None}, "C": {"rs_score": 3.0}}
    out = selection.add_percentiles(scores)
    assert out["B"]["rs_pctile"] is None
    assert out["A"]["rs_pctile"] == pytest.approx(0.0)
    assert out["C"]["rs_pctile"] == pytest.approx(1.0)


def test_single_measurable_name_is_one():
    out = selection.add_percentiles({"A": {"rs_score": 1.0}, "B": {"rs_score": None}})
    assert out["A"]["rs_pctile"] == pytest.approx(1.0)
    assert out["B"]["rs_pctile"] is None


def test_empty_population_yields_all_none():
    out = selection.add_percentiles({"A": {"rs_score": None}})
    assert out["A"]["rs_pctile"] is None


def test_strong_rs_keeps_the_top_slice_and_excludes_unmeasurable():
    s = Settings(rs_pctile_keep=0.8)
    scores = selection.add_percentiles(
        {f"N{i}": {"rs_score": float(i)} for i in range(11)} | {"NULL": {"rs_score": None}}
    )
    strong = set(selection.strong_rs(scores, s))
    assert "NULL" not in strong
    # percentiles are i/10, so >= 0.8 is N8, N9, N10
    assert strong == {"N8", "N9", "N10"}


# --------------------------------------------------------------- sector ranking
def test_sector_ranking_uses_the_median_not_the_mean():
    """One outlier must not carry a dead sector to the top."""
    s = Settings(min_sector_members=3)
    scores = selection.add_percentiles(
        {
            # Sector A: one superstar, two laggards -> median is low
            "a1": {"rs_score": 100.0}, "a2": {"rs_score": 1.0}, "a3": {"rs_score": 2.0},
            # Sector B: three consistently decent -> median is high
            "b1": {"rs_score": 50.0}, "b2": {"rs_score": 51.0}, "b3": {"rs_score": 52.0},
        }
    )
    sector_of = {"a1": "A", "a2": "A", "a3": "A", "b1": "B", "b2": "B", "b3": "B"}
    ranks, medians, order = selection.sector_ranking(scores, sector_of, s)
    assert order[0] == "B", f"mean-based ranking would put A first; got {order}"
    assert ranks["B"] == 1
    assert medians["B"] > medians["A"]


def test_thin_sector_is_not_ranked_at_all():
    s = Settings(min_sector_members=5)
    scores = selection.add_percentiles({"a1": {"rs_score": 9.0}, "b1": {"rs_score": 1.0}})
    ranks, medians, order = selection.sector_ranking(scores, {"a1": "A", "b1": "B"}, s)
    assert order == []
    assert ranks == {}
    assert medians == {}


def test_unmapped_sector_is_never_bucketed_as_unknown():
    """An 'Unknown' bucket would be a fake peer group that could top the ranking."""
    s = Settings(min_sector_members=1)
    scores = selection.add_percentiles(
        {"x": {"rs_score": 9.0}, "y": {"rs_score": 8.0}, "z": {"rs_score": 7.0}}
    )
    ranks, _medians, order = selection.sector_ranking(
        scores, {"x": None, "y": None, "z": "Real"}, s
    )
    assert order == ["Real"]
    assert set(ranks) == {"Real"}
    assert "Unknown" not in ranks and None not in ranks


def test_top_sectors_returns_the_leading_third():
    order = ["A", "B", "C", "D", "E", "F"]
    assert selection.top_sectors(order, 0.33) == frozenset({"A", "B"})
    assert selection.top_sectors([], 0.33) == frozenset()
    # Never empty when there is at least one sector.
    assert selection.top_sectors(["Only"], 0.33) == frozenset({"Only"})


# -------------------------------------------------------------------- extension
def test_extension_atr_counts_atrs_above_sma20():
    assert selection.extension_atr(120.0, 100.0, 5.0) == pytest.approx(4.0)
    assert selection.extension_atr(100.0, 100.0, 5.0) == pytest.approx(0.0)
    assert selection.extension_atr(90.0, 100.0, 5.0) == pytest.approx(-2.0)


def test_extension_atr_is_none_on_missing_or_zero_inputs():
    assert selection.extension_atr(None, 100.0, 5.0) is None
    assert selection.extension_atr(120.0, None, 5.0) is None
    assert selection.extension_atr(120.0, 100.0, None) is None
    assert selection.extension_atr(120.0, 100.0, 0.0) is None

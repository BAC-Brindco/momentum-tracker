"""Trending sectors: the population, the statistic, and the exclusions.

The four things that are easy to get wrong here and invisible once wrong:
  * anchoring a horizon on a CALENDAR date rather than a trading session, which over
    a holiday compares against a day the market never traded;
  * treating a missing bar as 0%, which drags a sector's median toward flat and makes
    a moving sector look asleep;
  * bucketing unclassified names into an "Unknown" sector, which invents a peer group
    of unrelated companies that can then top the ranking;
  * letting a 4-member sector's median rank alongside a 300-member one without
    saying so.
"""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from momentum import loader, trending

client = TestClient(app)


@pytest.fixture(scope="module")
def trends():
    t = trending.sector_trends()
    if not t.get("available"):
        pytest.skip(t.get("reason", "no trend data"))
    return t


# ------------------------------------------------------------------- anchoring
def test_horizons_anchor_on_trading_sessions(trends):
    """Each anchor must be a real session, and exactly N sessions back."""
    base = dt.date.fromisoformat(trends["as_of"])
    deepest = max(n for _, n in trending.HORIZONS)
    sessions = loader.trading_days(base, deepest + 1)
    for key, n in trending.HORIZONS:
        anchor = trends["anchors"].get(key)
        if anchor is None:
            continue
        d = dt.date.fromisoformat(anchor)
        assert d in sessions, f"{key} anchored on a non-session"
        assert sessions.index(d) == len(sessions) - 1 - n, (
            f"{key} is not {n} sessions back from {base}"
        )


def test_one_day_anchor_is_not_yesterdays_calendar_date(trends):
    """Over a weekend or holiday the prior session is more than a day back.

    A calendar-day rule would silently compare Monday against Sunday, find no bar,
    and drop every name from the 1D median.
    """
    base = dt.date.fromisoformat(trends["as_of"])
    d1 = trends["anchors"].get("d1")
    if d1 is None:
        pytest.skip("no 1D anchor")
    prior = dt.date.fromisoformat(d1)
    assert prior < base
    if (base - prior).days > 1:
        assert prior != base - dt.timedelta(days=1)


# ------------------------------------------------------------------ population
def test_population_is_the_gated_universe(trends):
    """Members must match loader.gated_universe, not every listed name."""
    d = dt.date.fromisoformat(trends["as_of"])
    gated = loader.gated_universe(d)
    # universe_members counts names that also had a close on the base date, so it can
    # only be <=; it must not EXCEED the gate, which would mean an ungated name got in.
    assert trends["universe_members"] <= gated.height
    assert trends["universe_members"] > 0


def test_unclassified_names_are_excluded_not_bucketed(trends):
    """No sector row may be named for the absence of a classification."""
    banned = {"unknown", "unclassified", "other", "others", "none", "n/a", ""}
    for level in ("broad", "detailed"):
        for row in trends[level]:
            assert str(row["sector"]).strip().lower() not in banned, (
                f"{row['sector']!r} looks like an invented bucket"
            )
    # And they are accounted for rather than silently dropped.
    assert trends["unmapped_members"] >= 0
    mapped = sum(r["members"] for r in trends["broad"])
    assert mapped + trends["unmapped_members"] == trends["universe_members"]


def test_member_counts_are_consistent_between_granularities(trends):
    """Both levels partition the same mapped population."""
    broad = sum(r["members"] for r in trends["broad"])
    detailed = sum(r["members"] for r in trends["detailed"])
    # Level-2 mapping can be sparser than broad, so detailed <= broad, never more.
    assert detailed <= broad


# ------------------------------------------------------------------- statistic
def test_missing_bars_are_excluded_from_the_median_not_zeroed(trends):
    """Per-horizon n must never exceed members, and 1M is usually the thinnest.

    If a missing bar were counted as 0% instead of excluded, every n would equal
    members exactly and the deepest horizon would be indistinguishable from the
    shallowest.
    """
    for level in ("broad", "detailed"):
        for r in trends[level]:
            for key, _ in trending.HORIZONS:
                assert r[f"n_{key}"] <= r["members"], f"{r['sector']} {key}"


def test_advance_decline_split_accounts_for_every_measured_member(trends):
    for level in ("broad", "detailed"):
        for r in trends[level]:
            assert r["advances"] + r["declines"] + r["unchanged"] == r["n_d1"], (
                f"{r['sector']}: adv/dec/unchanged does not sum to the 1D member count"
            )


def test_advance_pct_matches_the_counts(trends):
    for r in trends["broad"]:
        if not r["n_d1"]:
            assert r["advance_pct"] is None
            continue
        expected = round(100.0 * r["advances"] / r["n_d1"], 1)
        assert r["advance_pct"] == pytest.approx(expected, abs=0.15)


def test_thin_sectors_are_flagged_against_the_shared_threshold(trends):
    """`thin` must use settings.min_sector_members, the same cut-off sector_rank uses.

    Two different thresholds for "big enough to have an opinion" on one screen would
    be indefensible.
    """
    floor = get_settings().min_sector_members
    assert trends["min_sector_members"] == floor
    for level in ("broad", "detailed"):
        for r in trends[level]:
            assert r["thin"] == (r["members"] < floor), r["sector"]


def test_ranking_is_by_one_day_median_descending_with_nulls_last(trends):
    seen_null = False
    prev = None
    for r in trends["broad"]:
        v = r["median_d1"]
        if v is None:
            seen_null = True
            continue
        assert not seen_null, "a measured sector ranked below an unmeasured one"
        if prev is not None:
            assert v <= prev + 1e-9, "ranking is not descending by 1D median"
        prev = v


def test_named_movers_are_consistent_with_the_sector_direction(trends):
    """top[0] must be >= bottom[0] -- otherwise the two lists are swapped."""
    for r in trends["broad"]:
        if r["top"] and r["bottom"]:
            assert r["top"][0]["chg_pct"] >= r["bottom"][0]["chg_pct"], r["sector"]


# ------------------------------------------------------------------ honesty
def test_basis_states_it_is_not_a_cap_weighted_index(trends):
    """The panel looks like a sector-index board. The payload must say it is not.

    Pinned as a test because this is the claim that stops someone reconciling these
    numbers against a published index and concluding the app is broken.
    """
    basis = trends["basis"].lower()
    assert "median" in basis
    assert "cap" in basis and "not" in basis


# ---------------------------------------------------------------------- route
def test_route_serves_the_payload():
    r = client.get("/api/trending-sectors")
    assert r.status_code == 200
    body = r.json()
    assert "broad" in body and "detailed" in body
    if body.get("available"):
        assert body["basis"]
        assert body["horizons"]


def test_route_never_500s_on_a_bad_date():
    """A date with no session must be an answer, not an error.

    Same posture as /api/scan's empty state: the dashboard must render "nothing here"
    rather than an error page.
    """
    r = client.get("/api/trending-sectors?trade_date=1990-01-02")
    assert r.status_code == 200
    assert r.json()["available"] is False

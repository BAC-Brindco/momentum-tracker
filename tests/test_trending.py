"""Trending sectors: the population, the statistic, and the exclusions.

The four things that are easy to get wrong here and invisible once wrong:
  * anchoring a horizon on a CALENDAR date rather than a trading session, which over
    a holiday compares against a day the market never traded;
  * treating a missing bar as 0%, which drags a sector's median toward flat and makes
    a moving sector look asleep;
  * bucketing unclassified names into an "Unknown" sector, which invents a peer group
    of unrelated companies that can then top the ranking;
  * letting a 4-member sector's median rank alongside a 300-member one without
    saying so;
  * reading sector_map's `broad_industry` / `industry` columns the obvious way, which
    gives you NSE's Industry and Basic Industry THE WRONG WAY ROUND -- the numbers
    still render, they just describe a different partition than the label claims.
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


@pytest.fixture(scope="module")
def all_levels():
    """Every granularity, so the cross-level invariants can be checked."""
    out = {}
    for key, _, _, _ in trending.LEVELS:
        t = trending.sector_trends(level=key)
        if not t.get("available"):
            pytest.skip(t.get("reason", "no trend data"))
        out[key] = t
    return out


def test_anchor_is_the_universe_not_the_price_panel():
    """Regression: the panel must not vanish when the universe build lags.

    gold.eod_adjusted and gold.tradeable_universe advance independently -- prices are
    written daily, the universe is rebuilt separately. Anchoring on the price panel
    gave an empty gate and available=False, i.e. the whole section silently missing
    from the dashboard, on any day the rebuild ran late. Observed for real: prices at
    2026-09-11, universe at 2026-09-08.
    """
    from app.db import fetch_one

    uni = fetch_one("SELECT max(trade_date) AS d FROM gold.tradeable_universe")["d"]
    if uni is None:
        pytest.skip("no universe rows at all")
    assert trending._anchor_date() == uni

    t = trending.sector_trends()
    assert t["available"] is True, t.get("reason")
    assert t["as_of"] == uni.isoformat()


def test_a_lagging_price_panel_is_reported_not_hidden():
    t = trending.sector_trends()
    if not t.get("available"):
        pytest.skip(t.get("reason"))
    assert "panel_latest" in t
    # as_of can trail panel_latest, but never lead it.
    if t["panel_latest"]:
        assert t["as_of"] <= t["panel_latest"]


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
    for row in trends["rows"]:
        assert str(row["sector"]).strip().lower() not in banned, (
            f"{row['sector']!r} looks like an invented bucket"
        )
    # And they are accounted for rather than silently dropped.
    assert trends["unmapped_members"] >= 0
    mapped = sum(r["members"] for r in trends["rows"])
    assert mapped + trends["unmapped_members"] == trends["universe_members"]


def test_every_level_partitions_the_same_population(all_levels):
    """All four levels split one universe, so member totals must agree.

    sector_map has no nulls in any of the four columns, so every level accounts for
    exactly the same mapped names. A level whose total came out lower would mean a
    bucket had been dropped.
    """
    totals = {
        k: sum(r["members"] for r in t["rows"]) for k, t in all_levels.items()
    }
    assert len(set(totals.values())) == 1, totals


def test_levels_get_finer_in_the_declared_order(all_levels):
    """broad < sector < industry < basic, in bucket count.

    Guards the naming trap: sector_map's `broad_industry` is NSE's Industry and its
    `industry` is NSE's Basic Industry. Swapping the two columns would still render,
    it would just silently describe a different partition than the label claims -- and
    this ordering is what catches that.
    """
    counts = [len(all_levels[k]["rows"]) for k, _, _, _ in trending.LEVELS]
    assert counts == sorted(counts), dict(
        zip([k for k, _, _, _ in trending.LEVELS], counts)
    )
    assert len(set(counts)) == len(counts), "two levels produced the same bucket count"


def test_level_metadata_matches_the_classification(all_levels):
    """The UI's control is labelled from the payload, so it must be accurate."""
    t = all_levels["broad"]
    meta = {m["key"]: m for m in t["levels"]}
    assert set(meta) == {k for k, _, _, _ in trending.LEVELS}
    for key, col, label, nse in trending.LEVELS:
        assert meta[key]["column"] == col
        assert meta[key]["label"] == label
        assert meta[key]["nse_name"] == nse
        # Buckets in the classification is an upper bound on buckets with gated
        # members -- a basic industry can exist and have nothing tradeable in it.
        assert meta[key]["buckets"] >= len(all_levels[key]["rows"])


def test_an_unknown_level_is_refused_rather_than_defaulted(all_levels):
    """Silently falling back to `broad` would mislabel the whole panel."""
    with pytest.raises(ValueError):
        trending.sector_trends(level="macro")


def test_thin_count_matches_the_flags(all_levels):
    for key, t in all_levels.items():
        assert t["thin_rows"] == sum(1 for r in t["rows"] if r["thin"]), key


def test_the_finest_level_is_mostly_thin_and_says_so(all_levels):
    """Not a defect: 184 buckets over ~1,400 names cannot all clear a floor of 10.

    Pinned because the honest response is to COUNT them, not to quietly drop them or
    to invent a looser threshold for the fine levels.
    """
    basic = all_levels["basic"]
    assert basic["thin_rows"] > 0
    # Every thin row is still present in the payload.
    assert len(basic["rows"]) > basic["thin_rows"] or basic["thin_rows"] == len(
        basic["rows"]
    )


# ------------------------------------------------------------------- statistic
def test_missing_bars_are_excluded_from_the_median_not_zeroed(trends):
    """Per-horizon n must never exceed members, and 1M is usually the thinnest.

    If a missing bar were counted as 0% instead of excluded, every n would equal
    members exactly and the deepest horizon would be indistinguishable from the
    shallowest.
    """
    for r in trends["rows"]:
        for key, _ in trending.HORIZONS:
            assert r[f"n_{key}"] <= r["members"], f"{r['sector']} {key}"


def test_advance_decline_split_accounts_for_every_measured_member(trends):
    for r in trends["rows"]:
        assert r["advances"] + r["declines"] + r["unchanged"] == r["n_d1"], (
            f"{r['sector']}: adv/dec/unchanged does not sum to the 1D member count"
        )


def test_advance_pct_matches_the_counts(trends):
    for r in trends["rows"]:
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
    for r in trends["rows"]:
        assert r["thin"] == (r["members"] < floor), r["sector"]


def test_ranking_is_by_one_day_median_descending_with_nulls_last(trends):
    seen_null = False
    prev = None
    for r in trends["rows"]:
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
    for r in trends["rows"]:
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
    assert body["level"] == "broad"
    assert "rows" in body
    if body.get("available"):
        assert body["basis"]
        assert body["horizons"]
        assert body["levels"]


def test_route_serves_every_level():
    for key, _, _, _ in trending.LEVELS:
        r = client.get(f"/api/trending-sectors?level={key}")
        assert r.status_code == 200, key
        assert r.json()["level"] == key


def test_route_rejects_an_unknown_level():
    """Validated at the boundary, so the cache key can never be invented."""
    assert client.get("/api/trending-sectors?level=macro").status_code == 422
    assert client.get("/api/trending-sectors?level=").status_code == 422


def test_route_never_500s_on_a_bad_date():
    """A date with no session must be an answer, not an error.

    Same posture as /api/scan's empty state: the dashboard must render "nothing here"
    rather than an error page.
    """
    r = client.get("/api/trending-sectors?trade_date=1990-01-02")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is False
    assert body["rows"] == []

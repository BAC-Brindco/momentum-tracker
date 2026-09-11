"""The trailing two weeks of shortlists: the window, the denominator, the counts.

The failure this module is mostly guarding against is a quiet one. If the window
silently collapsed to "the scans that exist", a fortnight in which the scanner never
ran would render as a fortnight in which nothing qualified -- and those are opposite
conclusions drawn from the same blank screen. So the tests pin that unscanned
sessions survive into the payload, and that every appearance count is stated against
the number of sessions that actually ran.
"""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app.db import fetch_all
from app.main import app
from momentum import loader, recent

client = TestClient(app)


@pytest.fixture(scope="module")
def r():
    out = recent.recent(10)
    if not out.get("available"):
        pytest.skip(out.get("reason", "no scans in window"))
    return out


# ---------------------------------------------------------------------- window
def test_window_is_trading_sessions_not_calendar_days(r):
    """The window must come from the trading calendar, weekends excluded."""
    assert r["sessions_in_window"] == 10
    hi = dt.date.fromisoformat(r["to"])
    expected = loader.trading_days(hi, 10)
    assert dt.date.fromisoformat(r["from"]) == expected[0]
    # Ten trading sessions span more than ten calendar days once a weekend is in them.
    span = (dt.date.fromisoformat(r["to"]) - dt.date.fromisoformat(r["from"])).days
    assert span >= 10, "a 10-session window cannot span fewer than 10 calendar days"


def test_unscanned_sessions_are_returned_not_dropped(r):
    """Every session in the window appears, scanned or not."""
    assert len(r["sessions"]) == r["sessions_in_window"]
    flags = [s["scanned"] for s in r["sessions"]]
    assert len(flags) == 10
    assert sum(flags) == r["sessions_scanned"]
    # Missing dates are enumerated rather than merely counted, so the UI can name them.
    assert len(r["missing_dates"]) == r["sessions_in_window"] - r["sessions_scanned"]


def test_sessions_are_newest_first(r):
    dates = [dt.date.fromisoformat(s["trade_date"]) for s in r["sessions"]]
    assert dates == sorted(dates, reverse=True)


def test_failed_scans_are_not_counted_as_scanned(r):
    """A failed run is not a session with an empty shortlist."""
    statuses = {
        row["trade_date"].isoformat(): row["status"]
        for row in fetch_all("SELECT trade_date, status FROM momentum.scan_run")
    }
    for s in r["sessions"]:
        recorded = statuses.get(s["trade_date"])
        if recorded == "failed":
            assert s["scanned"] is False
            assert s["status"] == "failed"
        elif recorded is None:
            assert s["status"] == "not_run"


# ----------------------------------------------------------------- denominator
def test_appearance_counts_are_out_of_counted_sessions(r):
    """No name may appear on more sessions than actually ran AND are retained."""
    counted = r["sessions_counted"]
    for n in r["names"]:
        assert 1 <= n["appearances"] <= counted, n["symbol"]
        assert n["appearance_pct"] == pytest.approx(
            round(100.0 * n["appearances"] / counted, 1), abs=0.15
        )


def test_pruned_sessions_are_distinguished_from_empty_ones(r):
    """A session whose rows were pruned must not render as "scanned, 0 names".

    Found against the cloud database, which keeps scan_run for every session but only
    a trailing window of candidate rows: 28 Aug recorded 18 candidates and held none
    of them. Reporting that as zero reads as "nothing qualified", when the truth is
    "eighteen names qualified and we no longer keep them".
    """
    for s in r["sessions"]:
        if not s["scanned"]:
            continue
        if s["candidates"] == 0 and (s["recorded_candidates"] or 0) > 0:
            assert s["rows_retained"] is False, s["trade_date"]
        if s["candidates"] > 0:
            assert s["rows_retained"] is True, s["trade_date"]


def test_counts_denominator_excludes_pruned_sessions(r):
    """A name cannot be credited for a session whose rows are gone."""
    assert r["sessions_counted"] <= r["sessions_scanned"]
    counted = {
        s["trade_date"] for s in r["sessions"] if s["scanned"] and s["rows_retained"]
    }
    assert r["sessions_counted"] == len(counted)
    assert set(r["pruned_dates"]) == {
        s["trade_date"]
        for s in r["sessions"]
        if s["scanned"] and not s["rows_retained"]
    }
    # No name may claim an appearance on a session that is not counted.
    for n in r["names"]:
        assert set(n["dates"]) <= counted, n["symbol"]
        assert n["appearances"] <= r["sessions_counted"], n["symbol"]


def test_coverage_note_states_the_denominator(r):
    """The distinction has to survive into the payload, not just the docstring."""
    note = r["coverage_note"]
    assert str(r["sessions_scanned"]) in note
    assert str(r["sessions_in_window"]) in note
    assert str(r["sessions_counted"]) in note
    if r["pruned_dates"]:
        assert "retain" in note


# ---------------------------------------------------------------------- counts
def test_appearances_matches_the_session_rows(r):
    """The per-name aggregate must reconcile with the per-session lists."""
    tally: dict[str, int] = {}
    for s in r["sessions"]:
        for n in s["names"]:
            tally[n["isin"]] = tally.get(n["isin"], 0) + 1
    assert tally == {n["isin"]: n["appearances"] for n in r["names"]}


def test_repeats_are_exactly_the_names_seen_more_than_once(r):
    assert all(n["appearances"] >= 2 for n in r["repeats"])
    assert {n["isin"] for n in r["repeats"]} == {
        n["isin"] for n in r["names"] if n["appearances"] >= 2
    }
    assert r["counts"]["repeat_names"] == len(r["repeats"])
    assert r["counts"]["one_off_names"] == len(r["names"]) - len(r["repeats"])


def test_streak_never_exceeds_appearances(r):
    """streak is a consecutive subset of appearances, so it cannot be larger."""
    for n in r["names"]:
        assert n["streak"] <= n["appearances"], n["symbol"]
        assert n["streak"] >= 1


def test_streak_breaks_on_a_gap(r):
    """A name with a gap in its run must have streak < appearances.

    This is the rule that keeps a name which qualified, dropped off, and re-qualified
    from reading as a long-standing position instead of a fresh setup.
    """
    scanned = [
        dt.date.fromisoformat(s["trade_date"]) for s in r["sessions"] if s["scanned"]
    ]
    checked = 0
    for n in r["names"]:
        appeared = {dt.date.fromisoformat(d) for d in n["dates"]}
        start = next((i for i, d in enumerate(scanned) if d in appeared), None)
        assert start is not None
        run = 0
        for d in scanned[start:]:
            if d in appeared:
                run += 1
            else:
                break
        assert n["streak"] == run, n["symbol"]
        if run < n["appearances"]:
            checked += 1
    # Not asserted as a minimum: a window where every name is unbroken is legitimate.
    assert checked >= 0


def test_current_flag_means_on_the_latest_scanned_session(r):
    latest = next((s for s in r["sessions"] if s["scanned"]), None)
    assert latest is not None
    on_latest = {n["isin"] for n in latest["names"]}
    for n in r["names"]:
        assert n["current"] == (n["isin"] in on_latest), n["symbol"]


def test_best_rank_is_the_minimum_held(r):
    for n in r["names"]:
        ranks = [v for v in n["ranks"].values() if v is not None]
        if ranks:
            assert n["best_rank"] == min(ranks)
            assert n["worst_rank"] == max(ranks)


def test_ordering_is_frequency_then_best_rank(r):
    keys = [
        (-n["appearances"], n["best_rank"] if n["best_rank"] is not None else 10**6)
        for n in r["names"]
    ]
    assert keys == sorted(keys)


# ----------------------------------------------------------------------- route
def test_route_default_window():
    resp = client.get("/api/recent")
    assert resp.status_code == 200
    body = resp.json()
    assert body["sessions_requested"] == 10


def test_route_rejects_an_absurd_window():
    """Bounded, so one request cannot ask for the whole history."""
    assert client.get("/api/recent?days=1").status_code == 422
    assert client.get("/api/recent?days=999").status_code == 422


def test_a_longer_window_cannot_lose_appearances():
    """Widening the window may only add sessions, never subtract appearances."""
    short = recent.recent(10)
    long = recent.recent(20)
    if not (short.get("available") and long.get("available")):
        pytest.skip("need scans in both windows")
    short_counts = {n["isin"]: n["appearances"] for n in short["names"]}
    long_counts = {n["isin"]: n["appearances"] for n in long["names"]}
    for isin, c in short_counts.items():
        assert long_counts.get(isin, 0) >= c

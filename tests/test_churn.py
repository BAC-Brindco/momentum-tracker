"""What's new since the last scan: the comparison basis and the streak rule.

The two things that are easy to get wrong and hard to notice:
  * comparing against a CALENDAR day rather than the previous SCAN, which reports
    every name as new every Monday;
  * counting total appearances rather than a consecutive run, which makes a name
    that qualified, dropped off for a week, and re-qualified look like a
    long-standing position instead of a fresh setup.
"""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app.db import fetch_all
from app.main import app
from momentum import churn

client = TestClient(app)


@pytest.fixture(scope="module")
def dates():
    return churn.scan_dates(60)


# ------------------------------------------------------------ comparison basis
def test_only_successful_scans_are_comparable(dates):
    """A failed scan must not become the baseline.

    2026-08-29 is a Saturday: the gate returned no securities and the scan was
    recorded as failed. Comparing against it would report every name as new.
    """
    statuses = {
        r["trade_date"]: r["status"]
        for r in fetch_all("SELECT trade_date, status FROM momentum.scan_run")
    }
    failed = {d for d, st in statuses.items() if st != "success"}
    assert not (set(dates) & failed), "a non-success scan entered the comparison list"


def test_comparison_is_against_the_previous_scan_not_yesterday(dates):
    """Over a weekend the prior scan is 3 calendar days back."""
    if len(dates) < 2:
        pytest.skip("need two scans")
    w = churn.whats_new(dates[0])
    if not w.get("available"):
        pytest.skip(w.get("reason"))
    prior = dt.date.fromisoformat(w["compared_to"])
    assert prior == dates[1]
    # And it is one SCAN apart even when it is several calendar days apart.
    assert w["sessions_between"] == 1
    if (dates[0] - prior).days > 1:
        assert prior != dates[0] - dt.timedelta(days=1), (
            "compared against a calendar day rather than the previous scan"
        )


def test_a_single_scan_reports_nothing_new_rather_than_everything(dates):
    """On a first-ever scan, "all 11 are new" is true and useless."""
    oldest = dates[-1]
    w = churn.whats_new(oldest)
    assert w["available"] is False
    assert "nothing to compare" in w["reason"] or "no successful scan" in w["reason"]


def test_an_unknown_date_is_reported_not_guessed():
    w = churn.whats_new(dt.date(2001, 1, 1))
    assert w["available"] is False
    assert "no successful scan" in w["reason"]


# ---------------------------------------------------------------- the partition
def test_new_carried_and_dropped_partition_the_two_scans(dates):
    if len(dates) < 2:
        pytest.skip("need two scans")
    w = churn.whats_new(dates[0])
    if not w.get("available"):
        pytest.skip(w.get("reason"))

    c = w["counts"]
    # Every current candidate is either new or carried, exactly once.
    assert c["new"] + c["carried"] == c["candidates"]
    cur_isins = {r["isin"] for r in w["new_entries"]} | {r["isin"] for r in w["carried"]}
    assert len(cur_isins) == c["candidates"], "a name appears in both new and carried"

    # Dropped must not overlap with current.
    dropped = {r["isin"] for r in w["dropped"]}
    assert not (dropped & cur_isins)


def test_carried_names_report_a_rank_change(dates):
    if len(dates) < 2:
        pytest.skip("need two scans")
    w = churn.whats_new(dates[0])
    if not w.get("available") or not w["carried"]:
        pytest.skip("no carried names on this pair")
    for r in w["carried"]:
        assert r["prior_rank"] is not None
        # Positive means moved UP the list.
        assert r["rank_change"] == r["prior_rank"] - r["rank"]


def test_new_names_carry_the_full_trade_details(dates):
    """A new reco is the actionable one, so it must arrive complete."""
    if len(dates) < 2:
        pytest.skip("need two scans")
    w = churn.whats_new(dates[0])
    if not w.get("available") or not w["new_entries"]:
        pytest.skip("no new names on this pair")
    for r in w["new_entries"]:
        for k in ("symbol", "sector", "rank", "conviction", "entry_ref", "stop",
                  "one_r", "shares", "pct_book", "signals"):
            assert k in r, f"new entry missing {k}"
        assert r["days_on_list"] >= 1


# ------------------------------------------------------------------- streaks
def test_days_on_list_counts_consecutive_scans(dates):
    """A gap resets the streak: a re-qualifying name is a fresh setup."""
    if len(dates) < 3:
        pytest.skip("need three scans")
    w = churn.whats_new(dates[0])
    if not w.get("available"):
        pytest.skip(w.get("reason"))

    for r in w["carried"]:
        n = r["days_on_list"]
        assert n >= 2, "a carried name must have at least two consecutive scans"
        # Verify against the raw appearances.
        appear = {
            x["trade_date"]
            for x in fetch_all(
                "SELECT trade_date FROM momentum.candidate WHERE isin = %s",
                (r["isin"],),
            )
        }
        expected = 0
        for d in dates:
            if d in appear:
                expected += 1
            else:
                break
        assert n == expected, f"{r['symbol']}: streak {n} != {expected}"


def test_a_new_name_has_a_streak_of_one(dates):
    if len(dates) < 2:
        pytest.skip("need two scans")
    w = churn.whats_new(dates[0])
    if not w.get("available") or not w["new_entries"]:
        pytest.skip("no new names")
    assert all(r["days_on_list"] == 1 for r in w["new_entries"])


# -------------------------------------------------------------------- the API
def test_whats_new_endpoint_shape():
    j = client.get("/api/whats-new").json()
    if not j.get("available"):
        pytest.skip(j.get("reason"))
    for k in ("as_of", "compared_to", "counts", "new_entries", "carried", "dropped"):
        assert k in j


def test_scan_rows_are_marked_new_or_carried():
    """The table must be able to mark new rows without a second request."""
    j = client.get("/api/scan?limit=50").json()
    if not j["scan_available"] or not j["candidates"]:
        pytest.skip("no scan")
    for c in j["candidates"]:
        for k in ("is_new", "days_on_list", "first_seen", "rank_change"):
            assert k in c, f"candidate missing {k}"
    # With more than one scan stored, newness must actually be determined.
    if len(churn.scan_dates(5)) > 1:
        assert any(c["is_new"] is not None for c in j["candidates"])


def test_annotation_failure_does_not_break_the_scan_endpoint(monkeypatch):
    """The shortlist is the product; a newness annotation is a nice-to-have."""
    monkeypatch.setattr(churn, "annotate", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    r = client.get("/api/scan?limit=3")
    assert r.status_code == 200
    assert r.json()["scan_available"] in (True, False)


# ------------------------------------------------------------- turnover reality
def test_turnover_is_high_because_triggers_are_events(dates):
    """Documents a measured property, so a future change that quietly makes the
    shortlist sticky is visible.

    The four trigger cells fire on EVENTS (a breakout bar, a cross bar, an RSI(2)
    upturn), not states. An event does not persist, so most of the list turns over
    every session. Measured 75-100% across three consecutive pairs.
    """
    if len(dates) < 2:
        pytest.skip("need two scans")
    w = churn.whats_new(dates[0])
    if not w.get("available") or w["counts"]["candidates"] == 0:
        pytest.skip("no candidates")
    turnover = w["counts"]["new"] / w["counts"]["candidates"]
    assert turnover > 0.4, (
        f"turnover fell to {turnover:.0%}; event-based triggers should not persist. "
        "If this is intentional, the shortlist has become a holdings list and the "
        "guide's description of it needs updating."
    )

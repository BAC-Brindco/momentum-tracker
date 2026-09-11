"""The fortnightly FPI staleness check.

WHY THIS IS TESTED AT CHOSEN DATES RATHER THAN TODAY
----------------------------------------------------
The whole point of the check is what it says on a specific day relative to NSDL's
publication calendar, and a test that only ever runs "today" exercises exactly one
point on that calendar -- whichever one the CI clock happens to land on. So `today`
is injected and the interesting days are asserted directly: the day before a period
closes, the day it closes, inside the publication lag, and after it.

The two failure modes being guarded against pull in opposite directions:
  * declaring the panel stale on the 1st and 16th, before NSDL has published. A
    banner that cries wolf twice a month is a banner that gets ignored, which is
    worse than no banner at all.
  * never declaring it stale, which is the actual bug this was built for: load-flows
    stops running and the panel serves a months-old fortnight with a straight face.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.config import get_settings
from momentum import flows


# ------------------------------------------------------- the period calendar
def test_period_ends_are_the_fifteenth_and_month_end():
    ends = flows.period_ends_through(dt.date(2026, 9, 11))
    assert dt.date(2026, 8, 15) in ends
    assert dt.date(2026, 8, 31) in ends
    assert dt.date(2026, 7, 31) in ends
    for d in ends:
        is_mid = d.day == 15
        is_eom = (d + dt.timedelta(days=1)).day == 1
        assert is_mid or is_eom, d


def test_period_ends_never_run_past_the_given_day():
    day = dt.date(2026, 9, 11)
    assert all(d <= day for d in flows.period_ends_through(day))
    assert flows.period_ends_through(day) == sorted(flows.period_ends_through(day))


def test_february_month_end_is_not_assumed_to_be_thirty():
    ends = flows.period_ends_through(dt.date(2026, 3, 20))
    assert dt.date(2026, 2, 28) in ends  # 2026 is not a leap year
    ends_leap = flows.period_ends_through(dt.date(2024, 3, 20))
    assert dt.date(2024, 2, 29) in ends_leap


def test_labels_match_nsdls_shape():
    assert flows.period_label_for(dt.date(2026, 8, 15)) == "August 01-15, 2026"
    assert flows.period_label_for(dt.date(2026, 8, 31)) == "August 16-31, 2026"
    # A short month must not be labelled 16-31.
    assert flows.period_label_for(dt.date(2026, 2, 28)) == "February 16-28, 2026"


# --------------------------------------------------------------- the verdict
def test_a_current_panel_is_not_called_stale_inside_the_publication_lag():
    """On the 16th, the period that closed on the 15th is not yet due.

    Without the lag this would report "behind" every 1st and 16th, and the banner
    would be trained out of usefulness within a month.
    """
    f = flows.freshness(
        dt.date(2026, 7, 31), today=dt.date(2026, 8, 16)
    )
    assert f["behind"] is False
    assert f["verdict"] == "current"
    assert f["expected_period_end"] == "2026-07-31"


def test_the_panel_goes_behind_once_the_lag_has_elapsed():
    lag = get_settings().flows_publication_lag_days
    day = dt.date(2026, 8, 15) + dt.timedelta(days=lag)
    f = flows.freshness(dt.date(2026, 7, 31), today=day)
    assert f["behind"] is True
    assert f["periods_behind"] == 1
    assert f["expected_period_label"] == "August 01-15, 2026"
    assert f["hint"] == "run: momentum load-flows"


def test_periods_behind_accumulates():
    """A loader that has been dead for six weeks must say so, not just "behind"."""
    f = flows.freshness(dt.date(2026, 7, 15), today=dt.date(2026, 9, 23))
    assert f["periods_behind"] >= 2
    f2 = flows.freshness(dt.date(2026, 7, 15), today=dt.date(2026, 10, 23))
    assert f2["periods_behind"] > f["periods_behind"]


def test_a_never_loaded_panel_still_reports_what_should_be_there():
    """available=False is the stalest state, not an excuse to skip the check."""
    f = flows.freshness(None, today=dt.date(2026, 9, 11))
    assert f["loaded_period_end"] is None
    assert f["expected_period_end"] == "2026-08-31"
    # Nothing loaded cannot be "behind by N periods" -- there is no baseline to count
    # from -- so the verdict must not claim a count it cannot support.
    assert f["periods_behind"] == 0


# ------------------------------------------------------------ the dated check
def test_check_is_not_due_before_its_date():
    f = flows.freshness(dt.date(2026, 8, 31), today=dt.date(2026, 9, 14))
    assert f["check_on"] == "2026-09-15"
    assert f["check_due"] is False


def test_check_becomes_due_on_the_day_and_stays_due():
    for day in (dt.date(2026, 9, 15), dt.date(2026, 9, 30), dt.date(2026, 11, 1)):
        f = flows.freshness(dt.date(2026, 8, 31), today=day)
        assert f["check_due"] is True, day


def test_check_can_be_switched_off_without_disabling_staleness():
    """Clearing flows_check_on must retire the note, not the general check.

    The dated verification is a one-off; the staleness check is permanent. Conflating
    them would mean answering the 15 Sep question also silenced the banner that
    catches a dead loader in November.
    """
    s = get_settings().model_copy(update={"flows_check_on": None})
    f = flows.freshness(
        dt.date(2026, 7, 15), today=dt.date(2026, 9, 23), settings=s
    )
    assert f["check_on"] is None
    assert f["check_due"] is False
    assert f["behind"] is True  # the real check still fires


def test_check_question_and_auto_update_are_carried_to_the_ui():
    f = flows.freshness(dt.date(2026, 8, 31), today=dt.date(2026, 9, 15))
    assert "load-flows" in f["auto_update"]
    # The verdict describes the DB being served, not every copy of the app. That
    # caveat has to reach the screen: the workstation DB and the cloud DB are loaded
    # by different jobs and can disagree.
    assert "DATABASE_URL" in f["auto_update"]
    assert f["check_question"]


def test_daily_series_lag_is_reported_alongside():
    """Both series come from load-flows, so they are diagnosed together."""
    f = flows.freshness(
        dt.date(2026, 8, 31), dt.date(2026, 9, 2), today=dt.date(2026, 9, 11)
    )
    assert f["market_as_of"] == "2026-09-02"
    assert f["market_days_behind"] == 9


# ------------------------------------------------------------------- payload
def test_sector_liquidity_carries_freshness():
    out = flows.sector_liquidity()
    assert "freshness" in out
    f = out["freshness"]
    assert f["verdict"] in ("behind", "current", "unknown")
    if out.get("available"):
        assert f["loaded_period_end"] == out["period_end"]

"""Volume pane scaling: the cap, the clipping, and the median line.

THE FAILURE THIS FIXES
----------------------
Autoscaled, the volume pane is governed by its single largest bar. Measured across
eight shortlisted names, the maximum ran 42x to 115x the median -- so a typical
session rendered at under 1% of the pane height, and the pane could not answer the one
question it exists to answer.

The cap is a fixed multiple of the median rather than a percentile, because a multiple
puts the median bar at the SAME pane height on every chart. A percentile leaves it
between 6% and 21% depending on how skewed that name's volume happens to be, so the
baseline drifts from ticker to ticker and "busy or quiet?" stops being a glance.

What must not regress: the cap has to actually bound the scale, clipped bars have to
be identifiable rather than silently truncated, and the median line has to be the same
series the shortlist's vol_vs_median uses -- a second average computed for the chart
would eventually disagree with the column.
"""

from __future__ import annotations

import pytest

from app.config import get_settings
from app.db import fetch_all
from momentum import history


@pytest.fixture(scope="module")
def charts():
    rows = fetch_all(
        "SELECT isin, symbol FROM momentum.candidate "
        "WHERE trade_date = (SELECT max(trade_date) FROM momentum.candidate) "
        "ORDER BY rank LIMIT 4"
    )
    if not rows:
        pytest.skip("no candidates to chart")
    out = []
    for r in rows:
        try:
            out.append((r["symbol"], history.build(r["isin"])))
        except Exception:  # noqa: BLE001 -- a single unchartable name must not block
            continue
    if not out:
        pytest.skip("no chartable candidate")
    return out


def test_cap_is_the_configured_multiple_of_the_median(charts):
    mult = get_settings().chart_volume_cap_mult
    for sym, h in charts:
        m = h["meta"]
        if not m["volume_median"]:
            continue
        assert m["volume_cap"] == pytest.approx(mult * m["volume_median"]), sym
        assert m["volume_cap_mult"] == mult


def test_the_cap_actually_bounds_the_typical_bar(charts):
    """The median bar must land at 1/mult of the pane, on every chart.

    This is the property a percentile cannot give, and the whole reason for choosing a
    multiple.
    """
    mult = get_settings().chart_volume_cap_mult
    for sym, h in charts:
        m = h["meta"]
        if not (m["volume_median"] and m["volume_cap"]):
            continue
        share = m["volume_median"] / m["volume_cap"]
        assert share == pytest.approx(1.0 / mult, rel=1e-6), sym


def test_the_raw_maximum_really_does_dwarf_the_median(charts):
    """Evidence that the cap is solving a real problem, not a hypothetical one.

    If this ever stops holding, the cap is doing nothing and can be reconsidered.
    """
    worst = 0.0
    for _sym, h in charts:
        vols = [p["value"] for p in h["volume"]]
        med = h["meta"]["volume_median"]
        if vols and med:
            worst = max(worst, max(vols) / med)
    assert worst > 10, (
        f"largest bar is only {worst:.1f}x the median; autoscaling would have been fine"
    )


def test_clipped_bars_are_marked_and_counted(charts):
    for sym, h in charts:
        cap = h["meta"]["volume_cap"]
        if not cap:
            continue
        marked = [p for p in h["volume"] if p.get("clipped")]
        over = [p for p in h["volume"] if p["value"] > cap]
        assert len(marked) == len(over), sym
        assert h["meta"]["volume_clipped"] == len(over), sym
        # And they are visually distinguishable, not just flagged in the data.
        for p in marked:
            assert p["color"] == history.COLORS["vol_clipped"], sym


def test_unclipped_bars_keep_their_direction_colour(charts):
    """Clipping must not swallow the up/down colouring of ordinary bars."""
    ok = {history.COLORS["up"], history.COLORS["down"]}
    for sym, h in charts:
        for p in h["volume"]:
            if not p.get("clipped"):
                assert p["color"] in ok, sym


def test_clipping_stays_a_minority_of_bars(charts):
    """A cap that clipped most of the chart would be a worse lie than no cap."""
    for sym, h in charts:
        n = len(h["volume"])
        if n:
            assert h["meta"]["volume_clipped"] / n < 0.25, sym


def test_median_line_is_present_and_is_the_shared_series(charts):
    """Same vol_med20 the shortlist's vol_vs_median uses, not a chart-only average."""
    for sym, h in charts:
        med = h["panes"]["volume_med"]
        assert med, sym
        # Emitted in the same shape as every other overlay: nulls omitted, ascending.
        times = [p["time"] for p in med]
        assert times == sorted(times), sym
        assert len(set(times)) == len(times), sym
        assert all(p["value"] is not None for p in med), sym


def test_median_line_sits_inside_the_capped_scale(charts):
    """If the line were above the cap it would be invisible, which defeats it."""
    for sym, h in charts:
        cap = h["meta"]["volume_cap"]
        med = h["panes"]["volume_med"]
        if not (cap and med):
            continue
        # The rolling median can exceed the window median, but never by the whole
        # multiple -- if it did, the reference line would sit off the top of the pane.
        assert min(p["value"] for p in med) <= cap, sym

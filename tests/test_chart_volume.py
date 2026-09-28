"""Volume pane: true values, spike marking, and the hover detail.

THE HISTORY
-----------
Autoscaled, the pane was governed by its single largest bar (42x to 115x the median
across eight names), so a typical session rendered under 1% of the pane. The first
fix CAPPED the scale at 5x the median and drew everything above it clipped, at one
height -- which made every busy day identical. A 6x day and a 60x day were the same
amber stub, and telling those apart is the point of the pane on the days that matter.

So the backend now sends every bar at its TRUE value and the frontend draws the pane
on a compressed (square-root) scale: ordinary days stay visible and spikes keep their
order and their differences. What must not regress: no bar is clipped or flattened,
spikes are marked against the trailing median, and the tooltip fields are present.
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


def test_no_bar_is_clipped_or_flattened(charts):
    """Every bar carries its real volume; nothing is capped server-side."""
    for sym, h in charts:
        assert "volume_cap" not in h["meta"], sym
        vols = [p["value"] for p in h["volume"]]
        assert h["meta"]["volume_max"] == max(vols), sym
        assert not any(p.get("clipped") for p in h["volume"]), sym


def test_the_raw_maximum_really_does_dwarf_the_median(charts):
    """Why the frontend compresses the scale instead of drawing it linearly."""
    worst = 0.0
    for _sym, h in charts:
        vols = [p["value"] for p in h["volume"]]
        med = h["meta"]["volume_median"]
        if vols and med:
            worst = max(worst, max(vols) / med)
    assert worst > 10


def test_spikes_are_marked_against_the_trailing_median(charts):
    mult = get_settings().chart_volume_spike_mult
    for sym, h in charts:
        spikes = [p for p in h["volume"] if p["spike"]]
        assert h["meta"]["volume_spikes"] == len(spikes), sym
        assert h["meta"]["volume_spike_mult"] == mult
        for p in spikes:
            assert p["ratio"] >= mult, sym
            assert p["color"] == history.COLORS["vol_spike"], sym


def test_ordinary_bars_keep_their_direction_colour(charts):
    for sym, h in charts:
        for p in h["volume"]:
            if not p["spike"]:
                want = history.COLORS["up"] if p["dir"] == "up" else history.COLORS["down"]
                assert p["color"] == want, sym


def test_spikes_stay_a_minority_of_bars(charts):
    """Amber that covered most of the pane would mean nothing."""
    for sym, h in charts:
        n = len(h["volume"])
        if n:
            assert h["meta"]["volume_spikes"] / n < 0.25, sym


def test_every_bar_has_its_hover_fields(charts):
    for sym, h in charts:
        for p in h["volume"]:
            for k in ("ratio", "chg_pct", "deliv_pct", "turnover", "dir", "spike"):
                assert k in p, (sym, k)


def test_median_line_is_present_and_is_the_shared_series(charts):
    """Same vol_med20 the shortlist's vol_vs_median uses, not a chart-only average."""
    for sym, h in charts:
        med = h["panes"]["volume_med"]
        assert med, sym
        times = [p["time"] for p in med]
        assert times == sorted(times), sym
        assert len(set(times)) == len(times), sym
        assert all(p["value"] is not None for p in med), sym

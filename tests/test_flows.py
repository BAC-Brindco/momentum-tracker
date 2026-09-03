"""Sectoral liquidity: the crosswalk, the two granularities, and the chart contract.

The facts worth pinning are the ones that are easy to misread rather than the
arithmetic: that FPI sector data is fortnightly, that DII has no sector attribution
at all, and that nothing invents either.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import fetch_all, fetch_one
from app.main import app
from momentum import flows

client = TestClient(app)


@pytest.fixture(scope="module")
def panel():
    return flows.sector_liquidity()


# ------------------------------------------------------------------ the crosswalk
def test_nsdl_sectors_map_to_the_apps_own_taxonomy():
    """The crosswalk is DERIVED from momentum.sector_map, not hand-written.

    momentum.sector_map stores the source classification's level-2 sector, and those
    values match NSDL's current taxonomy. A hardcoded dictionary would drift from the
    mapping table the shortlist's own sector column uses.
    """
    cross = flows._crosswalk()
    assert cross, "no crosswalk entries -- has load-sectors been run?"
    # Every stored flow row for a current period should have resolved.
    unmapped = fetch_one(
        "SELECT count(*) AS n FROM momentum.sector_flow "
        "WHERE broad_sector IS NULL AND period_end >= "
        "(SELECT max(period_end) FROM momentum.sector_flow)"
    )
    assert unmapped["n"] == 0, "current-period NSDL sectors failed to crosswalk"


def test_non_sectors_are_excluded_not_bucketed():
    """"Others" and "Sovereign" are not investable sectors and must not appear."""
    rows = fetch_all(
        "SELECT DISTINCT nsdl_sector FROM momentum.sector_flow"
    )
    names = {r["nsdl_sector"] for r in rows}
    assert not (names & flows.NON_SECTORS)


# ------------------------------------------------------- the two granularities
def test_panel_declares_the_fortnightly_cadence(panel):
    """A two-week-old fortnight read as today's flow is the obvious misuse."""
    if not panel["available"]:
        pytest.skip("flows not loaded")
    assert panel["cadence"] == "fortnightly"
    assert panel["period_label"]
    assert "fortnightly" in panel["notes"]["cadence"].lower()


def test_dii_is_market_wide_and_says_so(panel):
    """DII has NO sector breakdown in NSDL. It must never be served per sector."""
    if not panel["available"]:
        pytest.skip("flows not loaded")
    dii = [m for m in (panel["market"] or []) if m["investor"] == "DII"]
    if dii:
        assert dii[0]["scope"] == "market-wide, not sectoral"
    assert "no sector attribution" in panel["notes"]["dii"]
    # And nothing in the sector table is attributed to DII.
    rows = fetch_all("SELECT DISTINCT investor FROM momentum.market_flow")
    assert {r["investor"] for r in rows} <= {"DII", "FPI"}
    cols = fetch_all(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema='momentum' AND table_name='sector_flow'"
    )
    assert "investor" not in {c["column_name"] for c in cols}, (
        "sector_flow gained an investor column -- DII must not be storable per sector"
    )


def test_sector_and_market_flows_are_separate_tables():
    """Deliberate: a NULL sector in one table would invite a join that silently
    attributes a market-wide number to whichever sector was on screen."""
    tabs = fetch_all(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='momentum'"
    )
    names = {t["table_name"] for t in tabs}
    assert {"sector_flow", "market_flow"} <= names


# -------------------------------------------------------------- the panel payload
def test_panel_ranks_sectors_by_net_flow(panel):
    if not panel["available"]:
        pytest.skip("flows not loaded")
    vals = [s["net_inr_cr"] for s in panel["sectors"] if s["net_inr_cr"] is not None]
    assert vals == sorted(vals, reverse=True)
    assert [s["rank"] for s in panel["sectors"]] == list(
        range(1, len(panel["sectors"]) + 1)
    )


def test_direction_is_none_without_a_prior_fortnight(panel):
    """An arrow comparing against nothing is worse than no arrow."""
    if not panel["available"]:
        pytest.skip("flows not loaded")
    for s in panel["sectors"]:
        if s["net_prior_inr_cr"] is None:
            assert s["direction"] is None


def test_negative_means_selling_is_stated(panel):
    if not panel["available"]:
        pytest.skip("flows not loaded")
    assert "selling" in panel["notes"]["sign"].lower()


# ------------------------------------------------------- the drill-down contract
@pytest.fixture(scope="module")
def history():
    return client.get("/api/flows/Industrials?periods=60").json()


def test_history_is_chart_ready(history):
    """Lightweight Charts throws on unsorted or duplicated times."""
    if not history["available"]:
        pytest.skip("no stored history")
    times = [p["time"] for p in history["points"]]
    assert times == sorted(times), "points are not oldest-first"
    assert len(times) == len(set(times)), "duplicate periods"
    assert all(isinstance(p["value"], (int, float)) for p in history["points"])
    assert all(p["label"] for p in history["points"]), "every point needs its fortnight label"


def test_history_names_the_nsdl_sectors_it_sums():
    """A broad sector aggregates several NSDL ones; one number for six invites the
    question, so the components are named."""
    j = client.get("/api/flows/Consumer%20Discretionary").json()
    if not j["available"]:
        pytest.skip("no stored history")
    assert len(j["components"]) > 1
    assert all(isinstance(c, str) and c for c in j["components"])


def test_history_stats_distinguish_total_from_frequency():
    """A sector can net positive while selling in most fortnights, or the reverse.

    Both matter and neither implies the other, so both are reported.
    """
    j = client.get("/api/flows/Financial%20Services").json()
    if not j["available"]:
        pytest.skip("no stored history")
    st = j["stats"]
    assert st["inflow_periods"] + st["outflow_periods"] <= st["periods"]
    assert st["best"] >= st["worst"]
    assert 0 <= st["pct_periods_positive"] <= 100


def test_history_for_an_unknown_sector_is_empty_not_an_error():
    j = client.get("/api/flows/NotASector").json()
    assert j["available"] is False
    assert j["points"] == []


def test_flows_outage_does_not_break_the_dashboard(monkeypatch):
    """A churning nsdl_fpi output must degrade, not 500 the page."""
    def boom(*a, **k):
        raise RuntimeError("parquet moved")

    monkeypatch.setattr(flows, "sector_liquidity", boom)
    r = client.get("/api/flows")
    assert r.status_code == 200
    assert r.json()["available"] is False
    assert "hint" in r.json()


# --------------------------------------------------------------- source fallback
def test_reader_accepts_parquet_or_csv():
    """nsdl_fpi is work in progress and does not emit both formats for every report --
    dii_daily_flows ships as CSV only. Requiring the parquet silently dropped DII."""
    s = Settings()
    base = s.flows_root
    if base is None or not base.exists():
        pytest.skip("flows source not present")
    got = flows._pick(base, flows.DII_PARQUET)
    assert got is not None, "DII source not found in either format"
    assert got.suffix in (".parquet", ".csv")

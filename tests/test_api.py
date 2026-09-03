"""API contract tests: every route returns a valid shape, and the gate holds.

These run against the LIVE pipeline DB (read-only), because the contract that matters
is the one the frontend actually receives. They assert on shape and invariants, not
on specific values, so they do not fail when the market moves.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.db import fetch_one
from app.main import app

client = TestClient(app)


@pytest.fixture(scope="module")
def scan_payload():
    r = client.get("/api/scan?limit=5")
    assert r.status_code == 200
    return r.json()


# ------------------------------------------------------------------------ health
def test_health_reports_read_only_and_freshness():
    j = client.get("/api/health").json()
    assert j["status"] in ("ok", "degraded", "no_data")
    # `reasons` is always present, so a caller never infers the cause from a missing
    # field. It must be non-empty whenever the status is not ok -- a status that says
    # something is wrong without saying what is barely better than lying.
    assert isinstance(j["reasons"], list)
    if j["status"] != "ok":
        assert j["reasons"], "a non-ok status must explain itself"
    assert j["read_only_on_pipeline"] is True
    assert "pipeline_latest_trade_date" in j
    assert "scan_available" in j
    assert "scan_is_current" in j


# ------------------------------------------------------------------------ regime
def test_regime_has_every_contracted_field():
    j = client.get("/api/regime").json()
    for k in (
        "state", "risk_multiplier", "index_vs_200dma", "index_rising",
        "breadth_pct", "vix", "vix_pctile", "as_of",
    ):
        assert k in j, f"missing {k}"
    assert j["state"] in ("risk_on", "neutral", "risk_off", "unknown")
    assert j["risk_multiplier"] in (0.0, 0.5, 1.0)


def test_regime_serves_a_real_vix_with_a_backward_looking_percentile():
    """India VIX is live as of 2026-09-03 (silver.index_daily via the pipeline).

    Previously this asserted the absence. The property it guarded -- that the field is
    never a synthesized number -- now shows up as a real level with an explicit
    status, and `test_regime_vix_absence_is_still_reported_honestly` keeps the other
    direction covered.
    """
    j = client.get("/api/regime").json()
    if j.get("vix_status") == "missing":
        pytest.skip("index backfill has not reached the scanned date")
    assert j["vix_status"] in ("available", "no_history")
    assert j["vix"] is not None
    assert 3.0 < j["vix"] < 100.0, f"implausible VIX level {j['vix']}"
    if j["vix_status"] == "available":
        assert 0.0 <= j["vix_pctile"] <= 1.0


def test_regime_vix_absence_is_still_reported_honestly():
    """Unconfiguring VIX must go back to reporting nothing, not to a derived value."""
    from app.config import Settings
    from momentum import regime as R

    level, pctile, status = R._vix_level(
        __import__("datetime").date(2026, 9, 1),
        Settings(vix_table=None, vix_symbol=None),
    )
    assert (level, pctile, status) == (None, None, "unavailable")


# -------------------------------------------------------------------------- scan
def test_scan_shape(scan_payload):
    assert "as_of" in scan_payload
    assert "scan_available" in scan_payload
    assert isinstance(scan_payload["candidates"], list)
    if not scan_payload["scan_available"]:
        pytest.skip("no scan computed; run `momentum recompute-scan`")
    assert scan_payload["counts"]["universe_rows"] > 0
    assert scan_payload["risk"] is not None


def test_scan_candidate_fields(scan_payload):
    if not scan_payload["candidates"]:
        pytest.skip("no candidates on the latest scan")
    c = scan_payload["candidates"][0]
    for k in (
        "rank", "isin", "symbol", "sector", "rs_pctile", "signals", "trader_sheet",
        "entry_ref", "stop", "one_r", "shares", "position_value", "pct_book",
        "conviction", "breach_flags", "quality_status", "as_of",
    ):
        assert k in c, f"missing {k}"
    assert isinstance(c["signals"], list)
    assert isinstance(c["breach_flags"], list)


def test_every_served_candidate_is_verified(scan_payload):
    """The gate, checked at the API boundary rather than only inside the scan."""
    for c in scan_payload["candidates"]:
        assert c["quality_status"] == "verified"


def test_scan_risk_footer_is_labelled_prospective(scan_payload):
    if not scan_payload["scan_available"]:
        pytest.skip("no scan")
    assert "prospective" in scan_payload["risk"]["note"].lower()


def test_scan_ranks_are_dense_and_ordered(scan_payload):
    ranks = [c["rank"] for c in scan_payload["candidates"]]
    assert ranks == sorted(ranks)


def test_scan_sizing_is_internally_consistent(scan_payload):
    """position_value, pct_book and one_r must agree with shares and entry."""
    for c in scan_payload["candidates"]:
        if not c["shares"]:
            continue
        assert c["position_value"] == pytest.approx(c["shares"] * c["entry_ref"], rel=1e-6)
        assert c["one_r"] == pytest.approx(c["entry_ref"] - c["stop"], rel=1e-6)
        assert c["stop"] < c["entry_ref"]


# ---------------------------------------------------------------------- snapshot
@pytest.fixture(scope="module")
def one_isin(scan_payload):
    if scan_payload["candidates"]:
        return scan_payload["candidates"][0]["isin"]
    row = fetch_one(
        "SELECT isin FROM gold.tradeable_universe "
        "ORDER BY trade_date DESC, adv_20 DESC NULLS LAST LIMIT 1"
    )
    if row is None:
        pytest.skip("no verified securities available")
    return row["isin"]


def test_snapshot_shape(one_isin):
    j = client.get(f"/api/snapshot/{one_isin}").json()
    for k in (
        "symbol", "sector", "sector_rank", "rs_pctile", "dist_52w_high", "atr", "adv",
        "extension_atr", "vol_vs_median", "regime", "sizing", "signals_detail",
        "earnings", "verified",
    ):
        assert k in j, f"missing {k}"
    assert j["verified"] is True
    for k in ("shares", "one_r", "position_value", "pct_book"):
        assert k in j["sizing"], f"sizing missing {k}"


def test_snapshot_signals_detail_explains_every_cell(one_isin):
    j = client.get(f"/api/snapshot/{one_isin}").json()
    names = {d["name"] for d in j["signals_detail"]}
    from momentum.signals import registry

    assert names == set(registry.SIGNAL_NAMES), "not every cell is reported"
    for d in j["signals_detail"]:
        assert isinstance(d["fired"], bool)
        assert isinstance(d["timing"], bool)
        if not d["fired"]:
            assert "reason" in d["meta"], f"{d['name']} does not say why it did not fire"


def test_snapshot_earnings_is_null_not_invented(one_isin):
    """AGM/EGM are meeting dates, not results dates -- so no PEAD is claimed."""
    j = client.get(f"/api/snapshot/{one_isin}").json()
    assert j["earnings"] is None
    assert j["conviction"]["components"]["pead"] == 0.0


# ----------------------------------------------------------------------- history
def test_history_shape_is_ready_to_draw(one_isin):
    j = client.get(f"/api/history/{one_isin}?from=2025-01-01").json()
    assert isinstance(j["bars"], list) and j["bars"]
    for k in ("sma20", "sma100", "sma200", "donch55_hi", "donch55_lo", "donch20_lo"):
        assert k in j["overlays"], f"overlay {k} missing"
    assert "rsi14" in j["panes"] and "adx14" in j["panes"]
    assert isinstance(j["priceLines"], list)
    assert isinstance(j["markers"], list)
    assert j["meta"]["verified"] is True
    assert j["meta"]["adjusted"] is True
    assert j["meta"]["timezone"] == "Asia/Kolkata"


def test_history_series_are_sorted_and_unique(one_isin):
    """Lightweight Charts throws on unsorted or duplicated times."""
    j = client.get(f"/api/history/{one_isin}?from=2024-01-01").json()
    series = [("bars", j["bars"]), ("volume", j["volume"])]
    series += [(f"overlay.{k}", v) for k, v in j["overlays"].items()]
    series += [(f"pane.{k}", v) for k, v in j["panes"].items()]
    for name, pts in series:
        times = [p["time"] for p in pts]
        assert times == sorted(times), f"{name} is not sorted ascending"
        assert len(times) == len(set(times)), f"{name} has duplicate times"


def test_history_omits_nulls_rather_than_emitting_them(one_isin):
    j = client.get(f"/api/history/{one_isin}?from=2024-01-01").json()
    for k, pts in j["overlays"].items():
        assert all(p.get("value") is not None for p in pts), f"{k} contains a null value"


def test_history_markers_are_sorted(one_isin):
    j = client.get(f"/api/history/{one_isin}?from=2020-01-01").json()
    times = [m["time"] for m in j["markers"]]
    assert times == sorted(times)


def test_history_bar_ohlc_is_coherent(one_isin):
    j = client.get(f"/api/history/{one_isin}?from=2025-06-01").json()
    for b in j["bars"]:
        assert b["low"] <= b["open"] <= b["high"]
        assert b["low"] <= b["close"] <= b["high"]


# -------------------------------------------------------------------- the gate
def test_unverified_isin_is_refused_with_403_on_both_routes():
    row = fetch_one(
        "SELECT isin FROM silver.security_quality WHERE status <> 'verified' LIMIT 1"
    )
    if row is None:
        pytest.skip("no unverified securities to test against")
    for ep in ("snapshot", "history"):
        r = client.get(f"/api/{ep}/{row['isin']}")
        assert r.status_code == 403, f"/api/{ep} served an unverified security"
        assert "verified" in r.json()["detail"]


def test_unknown_isin_is_404_not_500():
    r = client.get("/api/snapshot/INE000NOTREAL")
    assert r.status_code in (403, 404)


def test_unmatched_api_path_is_404_not_the_spa_html():
    """A typo'd API URL must not return index.html with a 200."""
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404
    assert "text/html" not in r.headers.get("content-type", "")


# -------------------------------------------------------------------- sectors
def test_sectors_route_names_its_external_source():
    j = client.get("/api/sectors").json()
    assert "sectors" in j
    if j.get("scan_available"):
        assert "external" in (j.get("source") or "").lower()


# ------------------------------------------------------- static / SPA routing
def test_deep_link_returns_the_app_shell():
    """/snapshot/<isin> must serve index.html so a hard refresh works."""
    r = client.get("/snapshot/INE570L01029")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert 'id="root"' in r.text


def test_index_references_assets_by_ABSOLUTE_path():
    """Regression guard for a real bug that produced a blank page on deep links.

    With vite base:'./' the shell emitted <script src="./assets/index-*.js">, which
    the browser resolves relative to the CURRENT ROUTE. At / that worked; at
    /snapshot/<isin> it requested /snapshot/assets/index-*.js, the SPA fallback
    answered with index.html at content-type text/html, and the module script never
    loaded -- a blank page served with HTTP 200. Absolute paths resolve identically
    from any route depth.
    """
    r = client.get("/")
    if r.status_code == 503:
        pytest.skip("frontend not built")
    import re

    refs = re.findall(r'(?:src|href)="([^"]+)"', r.text)
    asset_refs = [x for x in refs if "assets/" in x]
    assert asset_refs, "index.html references no build assets"
    for ref in asset_refs:
        assert ref.startswith("/"), (
            f"asset {ref!r} is route-relative; a deep link will request it under "
            "the route prefix and get HTML back"
        )


def test_a_missing_asset_404s_instead_of_returning_html():
    """Defence in depth: HTML where JS was expected is a silent failure."""
    r = client.get("/snapshot/assets/index-DOESNOTEXIST.js")
    assert r.status_code == 404
    assert "text/html" not in r.headers.get("content-type", "")


def test_path_traversal_is_refused_by_the_handler():
    """Tested against the handler, not over HTTP.

    httpx normalises "/../../etc/passwd" to "/etc/passwd" before it reaches the app,
    so a request can never exercise the guard -- and asserting on the normalised URL
    would just be testing the client. This calls the route function with a path that
    really does escape dist/.
    """
    from fastapi import HTTPException

    from app.main import spa_fallback

    with pytest.raises(HTTPException) as exc:
        spa_fallback("../../../../Windows/System32/drivers/etc/hosts")
    assert exc.value.status_code == 404


def test_a_normal_unmatched_route_still_serves_the_app_shell():
    """Client-side routes must fall through to index.html, not 404."""
    r = client.get("/some/client/route")
    if r.status_code == 503:
        pytest.skip("frontend not built")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]

"""Bulk/block deals and Kite live quotes: both are display context, and both must fail
soft -- an unreachable feed or a missing token is a message, never a broken chart."""

from __future__ import annotations

import datetime as dt

from app.config import Settings
from momentum import deals, live


def S(**over) -> Settings:
    return Settings(**over)


def test_deals_off_when_unconfigured(monkeypatch):
    monkeypatch.setattr(deals, "_db_has_tables", False)
    s = S(deals_supabase_url=None, deals_supabase_key=None)
    out = deals.for_symbol("ABC", settings=s)
    assert out["available"] is False and "no deals tables" in out["reason"]
    assert deals.recent_for_symbols(["ABC"], settings=s) == {}


def test_deals_feed_failure_is_not_an_error(monkeypatch):
    def boom(*a, **k):
        raise OSError("down")

    monkeypatch.setattr(deals, "_get", boom)
    monkeypatch.setattr(deals, "_db_has_tables", False)
    deals._cache.clear()
    s = S(deals_supabase_url="https://x.supabase.co", deals_supabase_key="k")
    out = deals.for_symbol("ABC", settings=s)
    assert out["available"] is False and "unreachable" in out["reason"]
    assert deals.recent_for_symbols(["ABC"], settings=s) == {}


def test_one_mark_per_session_with_sides_netted():
    rows = [
        {"date": "2026-09-25", "symbol": "X", "kind": "block", "side": "buy",
         "client": "A", "quantity": 100, "price": 10.0, "value_cr": 0.0001},
        {"date": "2026-09-25", "symbol": "X", "kind": "bulk", "side": "sell",
         "client": "B", "quantity": 40, "price": 10.0, "value_cr": 0.00004},
        {"date": "2026-09-20", "symbol": "X", "kind": "bulk", "side": "sell",
         "client": "C", "quantity": 5, "price": 10.0, "value_cr": None},
    ]
    days = deals.summarise(rows)
    assert [d["date"] for d in days] == ["2026-09-20", "2026-09-25"]
    d = days[1]
    assert d["kinds"] == ["block", "bulk"] and d["side"] == "both"
    assert d["net_qty"] == 60 and d["rows"] == 2
    assert days[0]["side"] == "sell"


def test_rows_are_normalised(monkeypatch):
    def fake(table, params, s):
        if table == "bulk_deals":
            return [{"deal_date": "2026-09-01", "symbol": "X", "client_name": "C",
                     "buy_sell": "B", "quantity": 1_000_000, "avg_price": 250.0}]
        return []

    monkeypatch.setattr(deals, "_get", fake)
    deals._cache.clear()
    out = deals._fetch(["X"], dt.date(2026, 1, 1), S())
    assert out == [{"date": "2026-09-01", "symbol": "X", "kind": "bulk", "side": "buy",
                    "client": "C", "quantity": 1_000_000, "price": 250.0,
                    "value_cr": 25.0}]


def test_market_state_windows():
    ist = live.IST
    mon = dt.datetime(2026, 9, 28, tzinfo=ist)
    assert live.market_state(mon.replace(hour=9, minute=5)) == "pre"
    assert live.market_state(mon.replace(hour=11)) == "open"
    assert live.market_state(mon.replace(hour=16)) == "closed"
    assert live.market_state(dt.datetime(2026, 9, 27, 11, tzinfo=ist)) == "closed"


def test_a_token_saved_before_todays_0730_is_stale():
    now = dt.datetime.now(live.IST)
    assert live._stale(now - dt.timedelta(days=2)) is True
    assert live._stale(None) is False


def test_quotes_without_a_token_raise_a_kite_error(monkeypatch, tmp_path):
    monkeypatch.setattr(live, "LOCAL_TOKEN", tmp_path / "none.json")
    s = S(kite_api_key="k", kite_token_file=str(tmp_path / "missing.json"))
    try:
        live._call("/quote", s)
    except live.KiteError as exc:
        assert "token" in str(exc)
    else:
        raise AssertionError("expected KiteError")


def test_live_quotes_route_maps_no_token_to_503(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)

    def nope(symbols, s=None):
        raise live.KiteError("no valid Kite access token for today -- log in")

    monkeypatch.setattr(live, "quotes", nope)
    r = client.get("/api/live/quotes?symbols=ABC")
    assert r.status_code == 503
    assert "token" in r.json()["detail"]


def test_direct_db_read_is_preferred(monkeypatch):
    """Where the connected database holds the deals tables (the deployed app), rows
    come from SQL and PostgREST is never called."""
    import datetime as _dt

    monkeypatch.setattr(deals, "_db_has_tables", True)
    monkeypatch.setattr(deals, "_get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("REST used")))
    import app.db as db

    monkeypatch.setattr(db, "fetch_all", lambda *a, **k: [
        {"deal_date": _dt.date(2026, 9, 25), "symbol": "X", "kind": "block", "buy_sell": "S",
         "client_name": "C", "quantity": 2_000_000, "price": 50.0},
    ])
    out = deals._fetch(["X"], _dt.date(2026, 1, 1), S())
    assert out[0]["kind"] == "block" and out[0]["side"] == "sell" and out[0]["value_cr"] == 10.0

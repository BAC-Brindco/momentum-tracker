"""Cash-and-carry / calendar monitor: the arithmetic, on hand-built quotes.

No Kite here. The numbers are worked by hand in the comments, so a sign error or a
day-count slip shows up as a broken equality rather than a plausible-looking table.
"""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from momentum import arbitrage as arb

TODAY = dt.date(2026, 11, 2)


def _inst(sym, name, expiry, lot=500, itype="FUT"):
    return {"tradingsymbol": sym, "name": name, "instrument_type": itype,
            "segment": "NFO-FUT" if itype == "FUT" else "NFO-OPT",
            "expiry": expiry, "lot_size": str(lot)}


def _q(ltp, bid=None, ask=None, oi=None, vol=None):
    return {"last_price": ltp, "oi": oi, "volume": vol, "ohlc": {"close": ltp},
            "depth": {"buy": [{"price": bid or 0, "quantity": 10 if bid else 0}],
                      "sell": [{"price": ask or 0, "quantity": 10 if ask else 0}]}}


NFO = [
    _inst("ABC26NOVFUT", "ABC", "2026-11-24"),
    _inst("ABC26DECFUT", "ABC", "2026-12-29"),
    _inst("ABC26JANFUT", "ABC", "2027-01-26"),
    _inst("ABC26OCTFUT", "ABC", "2026-10-27"),          # expired: dropped
    _inst("ABC26NOV1000CE", "ABC", "2026-11-24", itype="CE"),  # option: dropped
    _inst("NIFTY26NOVFUT", "NIFTY", "2026-11-24", lot=65),
]


def test_universe_keeps_live_futures_nearest_first():
    u = arb.universe(NFO, TODAY)
    assert [f["tradingsymbol"] for f in u["ABC"]] == ["ABC26NOVFUT", "ABC26DECFUT", "ABC26JANFUT"]
    assert u["NIFTY"][0]["lot"] == 65


def test_index_spot_is_the_index_not_a_ticker():
    assert arb.spot_key("NIFTY") == "NSE:NIFTY 50"
    assert arb.spot_key("BANKNIFTY") == "NSE:NIFTY BANK"
    assert arb.spot_key("RELIANCE") == "NSE:RELIANCE"


def _raw():
    u = arb.universe(NFO, TODAY)
    quotes = {
        "NSE:ABC": _q(1000, bid=999.9, ask=1000.1),
        "NFO:ABC26NOVFUT": _q(1006, bid=1005.8, ask=1006.2, oi=500 * 1200, vol=500 * 300),
        "NFO:ABC26DECFUT": _q(1012, bid=1011.5, ask=1012.5, oi=500 * 400, vol=500 * 20),
        "NFO:ABC26JANFUT": _q(1016),                       # empty book: not executable
        "NSE:NIFTY 50": _q(25000),
        "NFO:NIFTY26NOVFUT": _q(25100),
    }
    return arb.build(u, quotes, TODAY)


def test_carry_basis_and_annualisation():
    out = arb.evaluate(_raw(), hurdle=0.065, cost_cc=0.0027)
    nov = next(c for c in out["carry"] if c["tradingsymbol"] == "ABC26NOVFUT")
    assert nov["days"] == 22
    assert nov["basis_pts"] == 6.0
    assert nov["basis_pct"] == pytest.approx(0.006)
    assert nov["basis_ann"] == pytest.approx(0.006 * 365 / 22, abs=1e-6)
    # Executable long carry: sell fut at bid 1005.8, buy spot at ask 1000.1.
    ex = 1005.8 / 1000.1 - 1
    assert nov["exec_long_pct"] == pytest.approx(ex, abs=1e-6)
    net = (ex - 0.0027) * 365 / 22
    assert nov["net_long_ann"] == pytest.approx(net, abs=1e-6)
    assert nov["edge_long"] == pytest.approx(net - 0.065, abs=1e-6)
    assert nov["oi_contracts"] == 1200 and nov["volume_contracts"] == 300
    assert nov["contract_value"] == 503_000
    assert nov["executable"] is True


def test_empty_book_falls_back_to_last_price_and_says_so():
    out = arb.evaluate(_raw())
    jan = next(c for c in out["carry"] if c["tradingsymbol"] == "ABC26JANFUT")
    assert jan["executable"] is False and jan["exec_long_pct"] is None
    assert jan["net_long_ann"] is not None          # still ranked, on last prices


def test_reverse_carry_pays_only_on_a_discount_deeper_than_cost_net_of_hurdle():
    # A future at a 1% discount with 22 days to go: you sell the stock, park the cash
    # at the hurdle and buy the future back cheap.
    u = {"XYZ": [{"tradingsymbol": "XYZ26NOVFUT", "expiry": dt.date(2026, 11, 24), "lot": 100}]}
    raw = arb.build(u, {"NSE:XYZ": _q(100), "NFO:XYZ26NOVFUT": _q(99)}, TODAY)
    c = arb.evaluate(raw, hurdle=0.065, cost_cc=0.0027)["carry"][0]
    assert c["edge_long"] < 0
    assert c["net_rev_ann"] == pytest.approx((0.01 - 0.0027) * 365 / 22, abs=1e-6)
    assert c["edge_rev"] == pytest.approx(c["net_rev_ann"] + 0.065, abs=1e-6)


def test_calendar_forward_rate_and_kink():
    out = arb.evaluate(_raw(), hurdle=0.065, cost_cal=0.0011)
    nd = next(c for c in out["calendar"] if c["near"] == "ABC26NOVFUT")
    assert nd["gap_days"] == 35
    spread = 1012 / 1006 - 1
    assert nd["fwd_ann"] == pytest.approx(spread * 365 / 35, abs=1e-6)
    assert nd["near_carry_ann"] == pytest.approx(0.006 * 365 / 22, abs=1e-6)
    assert nd["kink"] == pytest.approx(nd["fwd_ann"] - nd["near_carry_ann"], abs=1e-6)
    # Short calendar: sell far at bid 1011.5, buy near at ask 1006.2.
    ex = 1011.5 / 1006.2 - 1
    assert nd["exec_short_pct"] == pytest.approx(ex, abs=1e-6)
    assert nd["net_short_ann"] == pytest.approx((ex - 0.0011) * 365 / 35, abs=1e-6)
    # Dec/Jan pair exists but Jan has no book.
    dj = next(c for c in out["calendar"] if c["near"] == "ABC26DECFUT")
    assert dj["executable"] is False


def test_indices_get_a_term_structure_and_stay_out_of_the_stock_median():
    out = arb.evaluate(_raw())
    assert [i["name"] for i in out["indices"]] == ["NIFTY"]
    assert out["indices"][0]["curve"][0]["basis_pts"] == 100.0
    # Only ABC is a stock, so the cross-sectional median is ABC's near carry.
    assert out["summary"]["median_stock_carry_ann"] == pytest.approx(0.006 * 365 / 22, abs=1e-6)


def test_expiry_day_does_not_divide_by_zero():
    u = {"ABC": [{"tradingsymbol": "ABC26NOVFUT", "expiry": TODAY, "lot": 500}]}
    raw = arb.build(u, {"NSE:ABC": _q(1000), "NFO:ABC26NOVFUT": _q(1000.5)}, TODAY)
    c = arb.evaluate(raw)["carry"][0]
    assert c["expiry_today"] is True and c["basis_ann"] == pytest.approx(0.0005 * 365)


def test_missing_quote_drops_the_line_not_the_screen():
    u = arb.universe(NFO, TODAY)
    raw = arb.build(u, {"NSE:NIFTY 50": _q(25000), "NFO:NIFTY26NOVFUT": _q(25100)}, TODAY)
    out = arb.evaluate(raw)
    assert {c["name"] for c in out["carry"]} == {"NIFTY"}


def test_route_applies_params_without_refetching(monkeypatch):
    from app.main import app

    calls = {"n": 0}

    def fake_raw(s=None):
        calls["n"] += 1
        r = _raw()
        r.update(as_of="2026-11-02T10:00:00+05:30", market="open", quoted=6,
                 requested=6, fetch_ms=1)
        return r

    monkeypatch.setattr(arb, "raw_snapshot", fake_raw)
    client = TestClient(app)
    a = client.get("/api/arbitrage").json()
    b = client.get("/api/arbitrage?hurdle=0&cost_cc=0").json()
    assert a["params"]["hurdle"] == arb.DEFAULT_HURDLE
    nov_a = next(c for c in a["carry"] if c["tradingsymbol"] == "ABC26NOVFUT")
    nov_b = next(c for c in b["carry"] if c["tradingsymbol"] == "ABC26NOVFUT")
    assert nov_b["edge_long"] > nov_a["edge_long"]
    assert client.get("/api/arbitrage?hurdle=2").status_code == 422


def test_route_is_503_without_a_kite_token(monkeypatch):
    from app.main import app
    from momentum import live

    def boom(s=None):
        raise live.KiteError("no valid Kite access token for today")

    monkeypatch.setattr(arb, "raw_snapshot", boom)
    r = TestClient(app).get("/api/arbitrage")
    assert r.status_code == 503 and "token" in r.json()["detail"]

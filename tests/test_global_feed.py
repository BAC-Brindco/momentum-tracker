"""Global feeds (Brent, S&P 500, E-mini): source choice, failover, staleness,
sessions, bars, and independence from Kite."""

from __future__ import annotations

import datetime as dt

import pytest

from momentum import global_feed as gf
from momentum import live, macro

UTC = dt.UTC


def _q(src, ltp, mins_ago=0, prev=100.0):
    return {"source": src, "ltp": ltp, "open": None, "high": ltp, "low": ltp,
            "prev_close": prev, "contract": "X", "contract_name": "X", "expiry": None,
            "volume": None,
            "last_trade": dt.datetime.now(UTC) - dt.timedelta(minutes=mins_ago)}


def _feeds(monkeypatch, cnbc, yahoo):
    """cnbc/yahoo: symbol -> quote dict, or an exception to raise."""
    def mk(table):
        def f(sym):
            v = table[sym]
            if isinstance(v, Exception):
                raise v
            return v
        return f
    monkeypatch.setattr(gf, "cnbc_quote", mk(cnbc))
    monkeypatch.setattr(gf, "yahoo_quote", mk(yahoo))


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    gf._q.clear()
    gf._b.clear()
    macro._snap.update(t=float("-inf"), val=None)
    monkeypatch.setattr(gf, "session_state", lambda key, now=None: "open")
    yield


def test_cnbc_is_primary_and_yahoo_cross_checks(monkeypatch):
    _feeds(monkeypatch, {"@LCO.1": _q("cnbc", 98.30)}, {"BZ=F": _q("yahoo", 98.32)})
    q = gf.brent_quote()
    assert q["source"] == "cnbc" and q["ltp"] == 98.30 and q["change_pct"] == -1.7
    assert q["check"]["source"] == "yahoo" and not q["check"]["disagree"]


def test_frozen_primary_loses_to_the_fresher_feed(monkeypatch):
    _feeds(monkeypatch, {"@LCO.1": _q("cnbc", 101.0, mins_ago=45)}, {"BZ=F": _q("yahoo", 98.3)})
    q = gf.brent_quote()
    assert q["source"] == "yahoo" and q["check"]["disagree"]  # 2.7% apart is flagged


def test_staleness_is_ignored_while_the_market_is_shut():
    c, y = _q("cnbc", 7773.95, mins_ago=50), _q("yahoo", 7773.95)
    assert gf.choose(c, y, is_open=False)[0]["source"] == "cnbc"
    assert gf.choose(c, y, is_open=True)[0]["source"] == "yahoo"


def test_one_feed_down_still_serves(monkeypatch):
    _feeds(monkeypatch, {"@LCO.1": gf.FeedError("HTTP 429")}, {"BZ=F": _q("yahoo", 98.3)})
    q = gf.brent_quote()
    assert q["source"] == "yahoo" and q["check"] is None and "cnbc" in q["errors"]


def test_both_down_serves_last_good_then_gives_up(monkeypatch):
    _feeds(monkeypatch, {"@LCO.1": _q("cnbc", 98.3)}, {"BZ=F": _q("yahoo", 98.3)})
    gf.brent_quote()
    _feeds(monkeypatch, {"@LCO.1": gf.FeedError("down")}, {"BZ=F": gf.FeedError("down")})
    gf._q["brent"]["t"] = float("-inf")
    q = gf.brent_quote()
    assert q["stale"] and q["ltp"] == 98.3

    gf._q["brent"].update(t=float("-inf"),
                          good_t=gf._q["brent"]["good_t"] - gf.LAST_GOOD_MAX_S - 1)
    with pytest.raises(gf.FeedError):
        gf.brent_quote()


def test_one_instrument_failing_leaves_the_others(monkeypatch):
    _feeds(monkeypatch,
           {"@LCO.1": gf.FeedError("x"), ".SPX": _q("cnbc", 7773.95, prev=7722.72)},
           {"BZ=F": gf.FeedError("x"), "^GSPC": _q("yahoo", 7773.95, prev=7722.72)})
    out = gf.quotes(["brent", "spx"])
    assert "error" in out["brent"]
    assert out["spx"]["ltp"] == 7773.95 and out["spx"]["change_pct"] == 0.66


def test_cnbc_index_after_the_close(monkeypatch):
    """2026-10-06 03:30 IST: CNBC had rolled previous_day_closing to the day's close
    and gave last_time as a bare date. The move must come from `change`."""
    raw = {"FormattedQuoteResult": {"FormattedQuote": [{
        "code": 0, "name": "S&P 500 Index", "last": "7,773.95", "change": "+51.23",
        "previous_day_closing": "7,773.95", "last_time": "2026-10-05", "altSymbol": ".SPX",
        "open": "7,730.86", "high": "7,794.35", "low": "7,727.59"}]}}
    monkeypatch.setattr(gf, "_get_json", lambda url, timeout=8.0: raw)
    q = gf.cnbc_quote(".SPX")
    assert q["prev_close"] == 7722.72 and q["contract"] is None
    assert q["last_trade"] == dt.datetime(2026, 10, 5, 16, 0, tzinfo=gf.NEW_YORK)


def test_venue_hours():
    lon, ny = gf.LONDON, gf.NEW_YORK
    assert gf._ice_brent(dt.datetime(2026, 10, 6, 12, 0, tzinfo=lon))
    assert not gf._ice_brent(dt.datetime(2026, 10, 6, 23, 30, tzinfo=lon))  # daily break
    assert not gf._ice_brent(dt.datetime(2026, 10, 10, 12, 0, tzinfo=lon))  # Sat
    assert gf._ice_brent(dt.datetime(2026, 10, 11, 23, 15, tzinfo=lon))     # Sun eve
    assert gf._nyse(dt.datetime(2026, 10, 6, 10, 0, tzinfo=ny))
    assert not gf._nyse(dt.datetime(2026, 10, 6, 16, 30, tzinfo=ny))
    assert gf._cme_equity(dt.datetime(2026, 10, 6, 3, 0, tzinfo=ny))        # overnight
    assert not gf._cme_equity(dt.datetime(2026, 10, 6, 17, 30, tzinfo=ny))  # break
    assert not gf._cme_equity(dt.datetime(2026, 10, 9, 17, 30, tzinfo=ny))  # Fri close


def test_bars_cut_to_the_session_in_five_minute_closes():
    t0 = dt.datetime(2026, 10, 6, 0, 58, tzinfo=gf.LONDON)
    pts = [(t0 + dt.timedelta(minutes=i), 100.0 + i) for i in range(12)]  # 00:58..01:09
    b = gf._bars_5m(pts, "brent")
    assert b["close"] == [106.0, 111.0]  # last close of 01:00-01:04 and 01:05-01:09
    assert b["t"] == ["05:30", "05:35"]  # 01:00 / 01:05 BST in IST


def test_index_bars_stop_at_the_us_close():
    t0 = dt.datetime(2026, 10, 5, 15, 50, tzinfo=gf.NEW_YORK)
    pts = [(t0 + dt.timedelta(minutes=i), 7700.0 + i) for i in range(30)]  # to 16:19
    b = gf._bars_5m(pts, "spx")
    assert b["t"][-1] == "01:25" and b["close"][-1] == 7709.0  # 15:55 ET bucket


def test_kite_down_does_not_blank_the_global_tiles(monkeypatch):
    def no_token(*_a, **_k):
        raise live.KiteError("no valid Kite access token for today")
    monkeypatch.setattr(macro, "resolve", no_token)
    _feeds(monkeypatch,
           {"@LCO.1": _q("cnbc", 98.3), ".SPX": _q("cnbc", 7773.95, prev=7722.72),
            "@SP.1": _q("cnbc", 7862.75, prev=7826.25)},
           {"BZ=F": _q("yahoo", 98.3), "^GSPC": _q("yahoo", 7773.95, prev=7722.72),
            "ES=F": _q("yahoo", 7862.75, prev=7826.25)})
    snap = macro.snapshot()
    by = {r["key"]: r for r in snap["board"]}
    assert by["brent"]["ltp"] == 98.3 and by["brent"]["currency"] == "USD"
    assert by["spx"]["ltp"] == 7773.95 and by["spx"]["alt"]["ltp"] == 7862.75
    assert by["nifty"]["ltp"] is None and "token" in by["nifty"]["error"]
    assert snap["kite_error"]

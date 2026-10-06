"""Brent from outside Kite: source choice, failover, staleness, session, bars."""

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


@pytest.fixture(autouse=True)
def _fresh_cache():
    gf._q.update(t=float("-inf"), val=None, good=None, good_t=None)
    gf._b.update(t=float("-inf"), val=None)
    macro._snap.update(t=float("-inf"), val=None)
    yield


def test_cnbc_is_primary_and_yahoo_cross_checks(monkeypatch):
    monkeypatch.setattr(gf, "cnbc_quote", lambda: _q("cnbc", 98.30))
    monkeypatch.setattr(gf, "yahoo_quote", lambda: _q("yahoo", 98.32))
    q = gf.brent_quote()
    assert q["source"] == "cnbc" and q["ltp"] == 98.30
    assert q["change_pct"] == -1.7
    assert q["check"]["source"] == "yahoo" and not q["check"]["disagree"]


def test_frozen_primary_loses_to_the_fresher_feed(monkeypatch):
    monkeypatch.setattr(gf, "cnbc_quote", lambda: _q("cnbc", 101.0, mins_ago=45))
    monkeypatch.setattr(gf, "yahoo_quote", lambda: _q("yahoo", 98.3))
    q = gf.brent_quote()
    assert q["source"] == "yahoo"
    assert q["check"]["disagree"]  # 2.7% apart is flagged, not hidden


def test_one_feed_down_still_serves(monkeypatch):
    def boom():
        raise gf.FeedError("HTTP 429")
    monkeypatch.setattr(gf, "cnbc_quote", boom)
    monkeypatch.setattr(gf, "yahoo_quote", lambda: _q("yahoo", 98.3))
    q = gf.brent_quote()
    assert q["source"] == "yahoo" and q["check"] is None and "cnbc" in q["errors"]


def test_both_down_serves_last_good_then_gives_up(monkeypatch):
    monkeypatch.setattr(gf, "cnbc_quote", lambda: _q("cnbc", 98.3))
    monkeypatch.setattr(gf, "yahoo_quote", lambda: _q("yahoo", 98.3))
    gf.brent_quote()

    def boom():
        raise gf.FeedError("down")
    monkeypatch.setattr(gf, "cnbc_quote", boom)
    monkeypatch.setattr(gf, "yahoo_quote", boom)
    gf._q["t"] = float("-inf")
    q = gf.brent_quote()
    assert q["stale"] and q["ltp"] == 98.3

    gf._q.update(t=float("-inf"), good_t=gf._q["good_t"] - gf.LAST_GOOD_MAX_S - 1)
    with pytest.raises(gf.FeedError):
        gf.brent_quote()


def test_ice_brent_hours():
    lon = gf.LONDON
    assert gf.session_state(dt.datetime(2026, 10, 6, 12, 0, tzinfo=lon)) == "open"     # Tue
    assert gf.session_state(dt.datetime(2026, 10, 6, 23, 30, tzinfo=lon)) == "closed"  # break
    assert gf.session_state(dt.datetime(2026, 10, 10, 12, 0, tzinfo=lon)) == "closed"  # Sat
    assert gf.session_state(dt.datetime(2026, 10, 11, 23, 15, tzinfo=lon)) == "open"   # Sun eve


def test_bars_cut_to_the_session_in_five_minute_closes():
    # 2026-10-06: 00:58 London (yesterday's tail) is dropped; 01:00..01:09 -> two buckets
    t0 = dt.datetime(2026, 10, 6, 0, 58, tzinfo=gf.LONDON)
    pts = [(t0 + dt.timedelta(minutes=i), 100.0 + i) for i in range(12)]  # 00:58..01:09
    b = gf._bars_5m(pts)
    assert b["close"] == [106.0, 111.0]  # last close of 01:00-01:04 and 01:05-01:09
    assert b["t"] == ["05:30", "05:35"]  # 01:00 / 01:05 BST in IST


def test_kite_down_does_not_blank_brent(monkeypatch):
    def no_token(*_a, **_k):
        raise live.KiteError("no valid Kite access token for today")
    monkeypatch.setattr(macro, "resolve", no_token)
    monkeypatch.setattr(gf, "cnbc_quote", lambda: _q("cnbc", 98.3))
    monkeypatch.setattr(gf, "yahoo_quote", lambda: _q("yahoo", 98.3))
    snap = macro.snapshot()
    by = {r["key"]: r for r in snap["board"]}
    assert by["brent"]["ltp"] == 98.3 and by["brent"]["currency"] == "USD"
    assert by["nifty"]["ltp"] is None and "token" in by["nifty"]["error"]
    assert snap["kite_error"]

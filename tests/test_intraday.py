"""The intraday re-scan's overlay, the login breaker, and the operator emails.

No network, no database. What must hold:
  * today's Kite bar is appended per ISIN, and names without one are LEFT OUT rather
    than scanned on yesterday's bar
  * a previous close that disagrees with ours by more than the tolerance holds the
    name out (an ex-date), while NSE's official-close vs last-trade gap does not
  * quotes that are not from today mean no session, not a scan of stale prices
  * the breaker refuses an automated login after two failures, and force overrides it
  * an email without SMTP credentials is skipped quietly, never raised
"""

from __future__ import annotations

import datetime as dt

import polars as pl
import pytest

from app.config import Settings
from momentum import intraday, kite_auth, live, notify

BASE = dt.date(2026, 9, 28)
DAY = dt.date(2026, 9, 29)


def _bars() -> pl.DataFrame:
    rows = []
    for isin, close in (("A", 100.0), ("B", 50.0), ("C", 200.0), ("D", 10.0)):
        for d, c in ((dt.date(2026, 9, 25), close * 0.98), (BASE, close)):
            rows.append({"isin": isin, "trade_date": d, "open": c, "high": c, "low": c,
                         "close": c, "volume": 1000.0, "circuit_flag": None})
    return pl.DataFrame(rows)


def _q(prev, ltp, day=DAY, o=None):
    return {"last_price": ltp, "volume": 500, "last_trade_time": f"{day} 11:02:00",
            "ohlc": {"open": o or prev, "high": max(prev, ltp), "low": min(prev, ltp),
                     "close": prev},
            "upper_circuit_limit": prev * 1.2, "lower_circuit_limit": prev * 0.8}


def _bench() -> pl.DataFrame:
    return pl.DataFrame({"trade_date": [BASE], "close": [25000.0], "high": [25100.0],
                         "low": [24900.0], "open": [24950.0], "volume": [None]})


def test_overlay_appends_today_and_leaves_out_the_rest():
    quotes = {
        "A": _q(100.0, 103.0),
        "B": _q(50.0 * 0.97, 49.0),   # official close 3% off our last trade: still scanned
        "C": _q(100.0, 101.0),        # prev close half ours: a 1:2 split goes ex today
        # D: no quote at all
    }
    stats: dict = {}
    ov = intraday.make_overlay(quotes, {"last_price": 25200.0, "ohlc": {"open": 25000.0}},
                               DAY, BASE, stats)
    d, bars, bench = ov(_bars(), _bench())
    assert d == DAY
    assert sorted(bars["isin"].unique().to_list()) == ["A", "B"]
    a_today = bars.filter((pl.col("isin") == "A") & (pl.col("trade_date") == DAY)).row(0, named=True)
    assert a_today["close"] == 103.0 and a_today["volume"] == 500.0
    assert bars.filter(pl.col("isin") == "A").height == 3
    assert stats["held_out"] == ["C"] and stats["quoted"] == 2 and stats["unquoted"] == 1
    assert bench["trade_date"].to_list()[-1] == DAY and bench["close"].to_list()[-1] == 25200.0


def test_quotes_from_yesterday_mean_no_session():
    quotes = {k: _q(v, v, day=BASE) for k, v in (("A", 100.0), ("B", 50.0))}
    ov = intraday.make_overlay(quotes, None, DAY, BASE, {})
    with pytest.raises(intraday.NoSession):
        ov(_bars(), _bench())


def test_untraded_name_has_no_bar():
    q = _q(100.0, 100.0)
    q["ohlc"]["open"] = 0
    assert intraday._bar(q, DAY) is None


def test_breaker_refuses_after_two_failures(monkeypatch):
    for n in ("KITE_API_KEY", "KITE_API_SECRET", "KITE_USER_ID", "KITE_PASSWORD",
              "KITE_TOTP_SECRET"):
        monkeypatch.setenv(n, "x")
    monkeypatch.setattr(live, "stored_session", lambda s: None)
    monkeypatch.setattr(kite_auth, "_failures_today", lambda s: 2)
    called = []
    monkeypatch.setattr(kite_auth, "request_token",
                        lambda *a: called.append(1) or (_ for _ in ()).throw(live.KiteError("x")))
    monkeypatch.setattr(kite_auth, "_attempt", lambda *a: None)
    with pytest.raises(live.KiteError, match="breaker open"):
        kite_auth.login(Settings())
    assert not called
    with pytest.raises(live.KiteError, match="^x$"):
        kite_auth.login(Settings(), force=True)
    assert called


def test_email_without_credentials_is_skipped(monkeypatch, tmp_path):
    monkeypatch.delenv("SMTP_USER", raising=False)
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    monkeypatch.chdir(tmp_path)
    assert notify.send("Live scan", "FAILED", "x") is False
    assert not (tmp_path / notify.SENT_MARKER).exists()


def test_recipient_is_fixed():
    assert notify.RECIPIENT == "parv.bangar@brindco.com"


def _universe(n: int, base_close: float = 100.0) -> pl.DataFrame:
    rows = []
    for i in range(n):
        for d in (dt.date(2026, 9, 25), BASE):
            rows.append({"isin": f"X{i}", "trade_date": d, "open": base_close,
                         "high": base_close, "low": base_close, "close": base_close,
                         "volume": 1000.0, "circuit_flag": None})
    return pl.DataFrame(rows)


def test_a_panel_sessions_behind_is_refused_not_scanned_on_a_gap():
    # 2026-10-22: mkt.eod ended 10-15, Kite's previous close was 10-21. Every name had
    # drifted a few percent; the scan stitched today onto last week and said success.
    n = 100
    quotes = {f"X{i}": _q(100.0 * (1 + (0.025 if i % 2 else -0.025)), 101.0) for i in range(n)}
    ov = intraday.make_overlay(quotes, None, DAY, BASE, {})
    with pytest.raises(intraday.PanelBehind, match="sessions between are missing"):
        ov(_universe(n), _bench())


def test_a_current_panel_with_close_noise_still_scans():
    # Last-traded vs official close differs by a fraction of a percent on most names
    # and by a few percent on some: that is a normal day, not a missing session.
    n = 100
    quotes = {f"X{i}": _q(100.0 * (1.03 if i < 10 else 1.002), 101.0) for i in range(n)}
    stats: dict = {}
    ov = intraday.make_overlay(quotes, None, DAY, BASE, stats)
    d, bars, _ = ov(_universe(n), _bench())
    assert d == DAY and stats["quoted"] == n

"""kite_data: the tracker's own EOD panel. Pure-logic tests; no Kite calls, no DB."""

from __future__ import annotations

import datetime as dt

from app.config import Settings
from momentum import kite_data as K
from momentum import live


def S(**over) -> Settings:
    return Settings(**over)


def test_series_suffixes_are_split_but_hyphenated_tickers_are_not():
    assert K.split_symbol("DPEL-SM") == ("DPEL", "SM")
    assert K.split_symbol("CORDSCABLE-BE") == ("CORDSCABLE", "BE")
    assert K.split_symbol("BAJAJ-AUTO") == ("BAJAJ-AUTO", "EQ")
    assert K.split_symbol("RELIANCE") == ("RELIANCE", "EQ")


def test_a_forming_candle_is_never_stored():
    ist = live.IST
    assert K.last_complete_session(dt.datetime(2026, 9, 28, 15, 0, tzinfo=ist)) == dt.date(2026, 9, 27)
    assert K.last_complete_session(dt.datetime(2026, 9, 28, 16, 5, tzinfo=ist)) == dt.date(2026, 9, 28)


def test_adv_is_a_20_session_mean_of_turnover_and_carries_prior_history():
    inst = {"symbol": "X", "series_flag": "EQ", "is_equity": True}
    cds = [[f"2026-09-{d:02d}T00:00:00+0530", 10, 10, 10, 10, 100] for d in range(1, 4)]
    rows = K._derive("INE000X01011", inst, cds, [0.0] * 19, S())
    # turnover = typical price 10 x 100 = 1000; first new day's window is 19 zeros + 1000
    assert rows[0][10] == 1000.0
    assert rows[0][11] == 1000.0 / 20
    assert rows[0][12] is True  # EQ equity is in the universe


def test_non_universe_series_and_non_equity_are_flagged_out():
    cds = [["2026-09-01T00:00:00+0530", 10, 10, 10, 10, 100]]
    be = K._derive("I", {"symbol": "X", "series_flag": "BE", "is_equity": True}, cds, [], S())
    etf = K._derive("I", {"symbol": "X", "series_flag": "EQ", "is_equity": False}, cds, [], S())
    assert be[0][12] is False and etf[0][12] is False


def test_readjusted_history_is_replaced_whole(monkeypatch):
    """Kite back-adjusts on a split: the overlap disagrees, so the full series is
    refetched and the event recorded, rather than splicing two price scales."""
    written: dict = {}

    def fake_write(targets, s, replace, upsert):
        written.setdefault("replace", {}).update(replace)
        written.setdefault("upsert", []).extend(upsert)

    calls: list = []

    def fake_candles(token, frm, to, h, lim):
        calls.append(frm)
        # the post-split series: every close is a fifth of what was stored
        return [[f"{(frm + dt.timedelta(days=i)).isoformat()}T00:00:00+0530", 20, 20, 20, 20, 500]
                for i in range(3)]

    class _Cur:
        def __init__(self):
            self.q = ""

        def execute(self, q, p=None):
            self.q = q

        def fetchall(self):
            if "FROM mkt.instrument" in self.q:
                return [("INE000X01011", "X", 1, "EQ", True, dt.date(2026, 9, 25))]
            return [("INE000X01011", dt.date(2026, 9, 24), 100.0, 1.0),
                    ("INE000X01011", dt.date(2026, 9, 25), 100.0, 1.0)]

        def executemany(self, *a, **k):
            written.setdefault("events", []).append(a)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Conn:
        def cursor(self, **k):
            return _Cur()

    from contextlib import contextmanager

    @contextmanager
    def fake_conn(t, s):
        yield _Conn()

    monkeypatch.setattr(K, "_conn", fake_conn)
    monkeypatch.setattr(K, "_write", fake_write)
    monkeypatch.setattr(K, "candles", fake_candles)
    monkeypatch.setattr(K, "_headers", lambda s: {})
    out = K.sync_bars(["default"], S(kite_overlap_days=2))
    assert out["refetched"] == 1 and out["adjustments"] == 1
    assert "INE000X01011" in written["replace"]
    assert calls[-1] == S().kite_history_start  # the second fetch was the full history

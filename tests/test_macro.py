"""The markets board's pure pieces: contract roll, gold conversion, venue hours."""

from __future__ import annotations

import datetime as dt

from momentum import macro

IST = macro.IST


def _fut(sym: str, name: str, expiry: str) -> dict:
    return {"tradingsymbol": sym, "name": name, "instrument_type": "FUT", "expiry": expiry}


def test_gold_rolls_off_the_expiring_contract():
    """2026-10-05: OCT expired that day with 7 lots traded; DEC was the live one."""
    rows = [_fut("GOLD26OCTFUT", "GOLD", "2026-10-05"), _fut("GOLD26DECFUT", "GOLD", "2026-12-04")]
    assert macro.pick_future(rows, "GOLD", dt.date(2026, 10, 5), 8)["tradingsymbol"] == "GOLD26DECFUT"
    assert macro.pick_future(rows, "GOLD", dt.date(2026, 9, 20), 8)["tradingsymbol"] == "GOLD26OCTFUT"


def test_usdinr_skips_weeklies_and_other_roots():
    rows = [
        _fut("USDINR26O09FUT", "USDINR", "2026-10-09"),
        _fut("USDINR26OCTFUT", "USDINR", "2026-10-28"),
        _fut("GOLDM26OCTFUT", "GOLDM", "2026-10-05"),
    ]
    got = macro.pick_future(rows, "USDINR", dt.date(2026, 10, 5), 2, monthly=True)
    assert got["tradingsymbol"] == "USDINR26OCTFUT"
    assert macro.pick_future(rows, "GOLD", dt.date(2026, 10, 1), 0) is None


def test_gold_usd_per_troy_ounce():
    # Rs 149,400 / 10 g at 96.485 -> ~$4,816/oz
    assert macro.gold_usd_oz(149_400, 96.485) == 4816.15
    assert macro.gold_usd_oz(None, 96.5) is None
    assert macro.gold_usd_oz(149_400, 0) is None


def test_mcx_evening_session_follows_us_daylight_time():
    summer = dt.datetime(2026, 10, 5, 23, 45, tzinfo=IST)   # US on EDT
    winter = dt.datetime(2026, 12, 7, 23, 45, tzinfo=IST)   # US on EST
    assert macro.session_state("MCX", summer) == "open"
    assert macro.session_state("MCX", winter) == "closed"
    assert macro.session_state("NSE", summer) == "closed"
    assert macro.session_state("CDS", dt.datetime(2026, 10, 5, 16, 0, tzinfo=IST)) == "open"
    assert macro.session_state("MCX", dt.datetime(2026, 10, 10, 12, 0, tzinfo=IST)) == "closed"  # Sat


def test_inr_quotes_restate_in_usd():
    # MCX crude Rs 8,669/bbl at 96.49 -> ~$89.84/bbl; the ETF at Rs 107.15 -> ~$1.1105
    assert macro.to_usd(8669, 96.49) == 89.84
    assert macro.to_usd(107.15, 96.49, digits=4) == 1.1105
    assert macro.to_usd(None, 96.49) is None


def test_no_kite_proxies_left_and_the_globals_are_external():
    assert not [b for b in macro.BOARD if b.get("proxy")]
    assert {b["key"]: b["external"] for b in macro.BOARD if b.get("external")} == {
        "spx": "spx", "brent": "brent"}

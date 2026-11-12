"""Options analytics: the maths on hand-built quotes, and the routes on a stubbed Kite.

No Kite here. Prices are generated from Black-76 at a KNOWN vol so the solver has to
recover it; max pain, the build-up quadrant and the event split are worked by hand in
the comments, so a sign slip shows up as a broken equality rather than a plausible
table.
"""

from __future__ import annotations

import datetime as dt
import math

import pytest
from fastapi.testclient import TestClient

from momentum import options as o

R = 0.065
NOW = dt.datetime(2026, 11, 12, 11, 0, tzinfo=o.IST)
TODAY = NOW.date()
NEAR = dt.date(2026, 11, 23)
NEXT = dt.date(2026, 12, 29)


# ------------------------------------------------------------------- pricing
def test_black76_put_call_parity_and_intrinsic_floor():
    F, K, T = 1000.0, 980.0, 0.1
    c = o.black76(F, K, T, 0.25, "CE", R)
    p = o.black76(F, K, T, 0.25, "PE", R)
    # C - P = e^{-rT} (F - K)
    assert c - p == pytest.approx(math.exp(-R * T) * (F - K), abs=1e-9)
    assert c > math.exp(-R * T) * (F - K)
    assert o.black76(F, K, 0.0, 0.25, "CE", R) == pytest.approx(F - K)


@pytest.mark.parametrize("kind,K,sigma", [("CE", 1000, 0.25), ("PE", 1000, 0.25),
                                          ("CE", 1100, 0.40), ("PE", 900, 0.18), ("CE", 950, 0.60)])
def test_implied_vol_round_trips_through_black76(kind, K, sigma):
    F, T = 1000.0, 30 / 365
    px = o.black76(F, K, T, sigma, kind, R)
    assert o.implied_vol(px, F, K, T, kind, R) == pytest.approx(sigma, abs=2e-5)


def test_implied_vol_refuses_a_premium_at_or_under_intrinsic():
    F, K, T = 1000.0, 900.0, 0.1
    intrinsic = math.exp(-R * T) * 100
    assert o.implied_vol(intrinsic, F, K, T, "CE", R) is None
    assert o.implied_vol(intrinsic * 0.9, F, K, T, "CE", R) is None
    assert o.implied_vol(None, F, K, T, "CE", R) is None
    assert o.implied_vol(5.0, F, K, 0.0, "CE", R) is None


def test_delta_signs_and_atm_level():
    F, T = 1000.0, 30 / 365
    dc = o.delta(F, 1000, T, 0.25, "CE", R)
    dp = o.delta(F, 1000, T, 0.25, "PE", R)
    assert 0.45 < dc < 0.6
    assert -0.6 < dp < -0.4
    # discounted put-call delta identity: dc - dp = e^{-rT}
    assert dc - dp == pytest.approx(math.exp(-R * T), abs=1e-9)


def test_years_to_counts_to_the_close_on_expiry_day():
    assert o.years_to(TODAY, dt.datetime(2026, 11, 12, 15, 0, tzinfo=o.IST)) > 0
    assert o.years_to(TODAY, dt.datetime(2026, 11, 12, 15, 31, tzinfo=o.IST)) < 0
    assert o.years_to(NEAR, NOW) == pytest.approx((11 + 4.5 / 24) / 365, abs=1e-6)


# ------------------------------------------------------------------ universe
def _inst(sym, name, expiry, itype, strike="0", lot=500):
    return {"tradingsymbol": sym, "name": name, "instrument_type": itype, "strike": strike,
            "segment": "NFO-FUT" if itype == "FUT" else "NFO-OPT", "expiry": expiry, "lot_size": str(lot)}


def _chain_rows(name, expiry, strikes, lot=500):
    tag = expiry.strftime("%y%b").upper()
    rows = []
    for k in strikes:
        for kind in ("CE", "PE"):
            rows.append(_inst(f"{name}{tag}{int(k)}{kind}", name, expiry.isoformat(), kind, str(k), lot))
    return rows


STRIKES = [900, 920, 940, 960, 980, 1000, 1020, 1040, 1060, 1080, 1100]
NFO = (
    [_inst("ABC26NOVFUT", "ABC", NEAR.isoformat(), "FUT"),
     _inst("ABC26DECFUT", "ABC", NEXT.isoformat(), "FUT"),
     _inst("ABC26OCTFUT", "ABC", "2026-10-27", "FUT")]           # expired: dropped
    + _chain_rows("ABC", NEAR, STRIKES) + _chain_rows("ABC", NEXT, STRIKES)
    + _chain_rows("ABC", dt.date(2026, 10, 27), [1000])            # expired: dropped
    # An index with weeklies: 17 Nov (weekly), 23 Nov (monthly), 1 Dec (weekly), 29 Dec (monthly)
    + _chain_rows("NIFTY", dt.date(2026, 11, 17), [25000], 65)
    + _chain_rows("NIFTY", dt.date(2026, 11, 23), [25000], 65)
    + _chain_rows("NIFTY", dt.date(2026, 12, 1), [25000], 65)
    + _chain_rows("NIFTY", dt.date(2026, 12, 29), [25000], 65)
    + [_inst("NIFTY26NOVFUT", "NIFTY", "2026-11-23", "FUT", lot=65)]
)


def test_universe_groups_by_name_and_drops_expired():
    u = o.universe(NFO, TODAY)
    assert set(u) == {"ABC", "NIFTY"}
    assert u["ABC"]["kind"] == "stock" and u["NIFTY"]["kind"] == "index"
    assert [f["tradingsymbol"] for f in u["ABC"]["futures"]] == ["ABC26NOVFUT", "ABC26DECFUT"]
    assert set(u["ABC"]["expiries"]) == {NEAR, NEXT}
    assert len(u["ABC"]["expiries"][NEAR]) == 2 * len(STRIKES)
    assert u["NIFTY"]["lot"] == 65


def test_pick_expiries_is_near_then_the_first_monthly_after_it():
    u = o.universe(NFO, TODAY)
    # A stock: the first two months.
    assert o.pick_expiries(u["ABC"], NOW) == [NEAR, NEXT]
    # An index: this week's weekly, then the MONTHLY (23 Nov), not the next weekly.
    assert o.pick_expiries(u["NIFTY"], NOW) == [dt.date(2026, 11, 17), dt.date(2026, 11, 23)]
    # Once the 17th's close has passed, near is the monthly and next is December's monthly.
    later = dt.datetime(2026, 11, 17, 15, 45, tzinfo=o.IST)
    assert o.pick_expiries(u["NIFTY"], later) == [dt.date(2026, 11, 23), dt.date(2026, 12, 29)]


def test_quote_keys_include_spot_futures_and_optionally_a_band():
    u = o.universe(NFO, TODAY)
    keys = o.quote_keys(u["ABC"], [NEAR])
    assert keys[0] == "NSE:ABC"
    assert "NFO:ABC26NOVFUT" in keys and "NFO:ABC26DECFUT" in keys
    assert sum(1 for k in keys if k.endswith("CE") or k.endswith("PE")) == 2 * len(STRIKES)
    banded = o.quote_keys(u["ABC"], [NEAR], band=0.05, centre=1000)
    # 960..1040 inclusive: five strikes, two legs each
    assert sum(1 for k in banded if k.endswith("CE") or k.endswith("PE")) == 10
    assert o.quote_keys(u["NIFTY"], [])[0] == "NSE:NIFTY 50"


def test_batches_respect_both_the_count_and_the_byte_budget():
    short = [f"NSE:{i:04d}" for i in range(1200)]
    assert [len(b) for b in o.batches(short)] == [500, 500, 200]
    # 26-char keys: 29 bytes each, so 11,000 bytes holds 379 -- under the 500 count.
    long_keys = [f"NFO:BANKNIFTY26NOV{55000 + 100 * i}CE"[:26] for i in range(800)]
    bs = o.batches(long_keys)
    assert all(sum(len(k) + 3 for k in b) <= o.QUERY_BUDGET for b in bs)
    assert all(len(b) <= 500 for b in bs)
    assert sum(len(b) for b in bs) == 800
    assert o.batches([]) == []


# ------------------------------------------------------------------- compute
def test_interpolate_is_linear_and_none_outside():
    assert o.interpolate([1, 3], [10, 30], 2) == 20
    assert o.interpolate([3, 1], [30, 10], 1.5) == 15      # unsorted input is fine
    assert o.interpolate([1, 3], [10, 30], 4) is None
    assert o.interpolate([1], [10], 1) == 10


def test_max_pain_is_worked_by_hand():
    # strikes 90 / 100 / 110; call OI 10 / 50 / 0; put OI 0 / 40 / 20.
    #   S=90:  puts ITM 100 (40 x 10) + 110 (20 x 20)        = 800
    #   S=100: call 90 (10 x 10) + put 110 (20 x 10)        = 300   <- minimum
    #   S=110: calls 90 (10 x 20) + 100 (50 x 10)           = 700
    rows = [
        {"strike": 90, "ce": {"oi": 10}, "pe": {"oi": 0}},
        {"strike": 100, "ce": {"oi": 50}, "pe": {"oi": 40}},
        {"strike": 110, "ce": {"oi": 0}, "pe": {"oi": 20}},
    ]
    assert o.max_pain(rows) == 100
    # Fewer than three strikes with OI: no answer rather than a trivial one.
    assert o.max_pain(rows[:2]) is None


def test_buildup_quadrants_and_tolerances():
    assert o.buildup(+0.01, +0.05) == "long_buildup"
    assert o.buildup(-0.01, +0.05) == "short_buildup"
    assert o.buildup(-0.01, -0.05) == "long_unwinding"
    assert o.buildup(+0.01, -0.05) == "short_covering"
    assert o.buildup(+0.001, +0.05) == "flat"          # price inside tolerance
    assert o.buildup(+0.01, +0.005) == "flat"          # OI inside tolerance
    assert o.buildup(None, 0.05) is None


def test_event_decomposition_by_hand():
    # iv1 30% over T1 = 0.05, iv2 22% over T2 = 0.15:
    #   V1 = 0.0045, V2 = 0.00726, b = (0.00726 - 0.0045) / 0.10 = 0.0276
    #   E  = 0.0045 - 0.0276 x 0.05 = 0.00312 -> sqrt = 5.586%, share 0.693, base 16.6%
    t = o.event_decomposition(0.30, 0.05, 0.22, 0.15)
    assert t["event_window"] == "near"
    assert t["event_move_pct"] == pytest.approx(math.sqrt(0.00312), abs=1e-4)
    assert t["event_share"] == pytest.approx(0.00312 / 0.0045, abs=1e-3)
    assert t["base_iv"] == pytest.approx(math.sqrt(0.0276), abs=1e-3)
    # A flat term structure has no event.
    flat = o.event_decomposition(0.25, 0.05, 0.25, 0.15)
    assert flat["event_move_pct"] is None or flat["event_move_pct"] < 1e-6
    # Near cheap, next rich: the event sits between the expiries.
    after = o.event_decomposition(0.20, 0.05, 0.35, 0.15)
    assert after["event_window"] == "next"
    assert o.event_decomposition(None, 0.05, 0.2, 0.15)["event_window"] is None


# --------------------------------------------------------------- a full chain
def _q(ltp, bid=None, ask=None, oi=None, vol=None, prev=None):
    return {"last_price": ltp, "oi": oi, "volume": vol, "ohlc": {"close": prev if prev is not None else ltp},
            "depth": {"buy": [{"price": bid or 0, "quantity": 10 if bid else 0}],
                      "sell": [{"price": ask or 0, "quantity": 10 if ask else 0}]}}


def _quotes(sigma_near=0.25, sigma_next=0.22, spot=1000.0, fut_near=1006.0, fut_next=1012.0,
            fut_prev=1000.0, oi_near=500 * 1000, oi_next=500 * 300):
    u = o.universe(NFO, TODAY)
    q = {
        "NSE:ABC": _q(spot, prev=990.0),
        "NFO:ABC26NOVFUT": _q(fut_near, bid=fut_near - 0.2, ask=fut_near + 0.2, oi=oi_near, prev=fut_prev),
        "NFO:ABC26DECFUT": _q(fut_next, oi=oi_next, prev=fut_prev + 6),
    }
    for e, F, sig in ((NEAR, fut_near, sigma_near), (NEXT, fut_next, sigma_next)):
        T = o.years_to(e, NOW)
        for inst in u["ABC"]["expiries"][e]:
            px = o.black76(F, inst["strike"], T, sig, inst["kind"], R)
            # OI shaped so the put wall is 960 and the call wall is 1040.
            if inst["kind"] == "CE":
                oi = 500 * (400 if inst["strike"] == 1040 else 100)
            else:
                oi = 500 * (300 if inst["strike"] == 960 else 80)
            q[f"NFO:{inst['tradingsymbol']}"] = _q(round(px, 2), oi=oi, vol=500 * 10)
    return u, q


def test_chain_recovers_the_vol_the_quotes_were_built_from():
    u, q = _quotes()
    c = o.chain(u["ABC"], [NEAR, NEXT], q, NOW, R)
    near, nxt = c["expiries"]
    assert near["forward_source"] == "future" and near["forward"] == 1006.0
    assert near["atm_iv"] == pytest.approx(0.25, abs=3e-3)       # rounding of 2dp premia
    assert nxt["atm_iv"] == pytest.approx(0.22, abs=3e-3)
    assert near["atm_strike"] == 1000
    assert near["move_pct"] == pytest.approx(0.25 * math.sqrt(near["T"]), abs=3e-3)
    assert near["move_1d_pct"] == pytest.approx(0.25 / math.sqrt(252), abs=3e-4)
    # A flat smile has no skew; the straddle is the sum of the ATM legs.
    assert abs(near["rr25"]) < 5e-3
    assert near["straddle"] == pytest.approx(
        q["NFO:ABC26NOV1000CE"]["last_price"] + q["NFO:ABC26NOV1000PE"]["last_price"], abs=1e-6)
    assert near["call_wall"] == 1040 and near["put_wall"] == 960
    assert near["call_oi"] == 500 * (400 + 100 * 10) and near["put_oi"] == 500 * (300 + 80 * 10)
    assert near["pcr_oi"] == pytest.approx(near["put_oi"] / near["call_oi"], abs=1e-4)
    assert near["n_iv"] == 2 * len(STRIKES)
    assert near["max_pain"] is not None and 940 <= near["max_pain"] <= 1060


def test_chain_reads_the_buildup_against_the_stored_previous_session():
    u, q = _quotes(fut_prev=1000.0, oi_near=500 * 1000, oi_next=500 * 300)
    # Future +0.6% on the day; total OI 650k vs 600k stored = +8.3% -> long build-up.
    prev = {"fut_oi_total": 500 * 1200, "strikes": {(NEAR.isoformat(), 1000.0): (500 * 90, 500 * 70)}}
    c = o.chain(u["ABC"], [NEAR, NEXT], q, NOW, R, prev)
    assert c["fut_oi_total"] == 500 * 1300
    assert c["fut_px_chg_pct"] == pytest.approx(0.006, abs=1e-6)
    assert c["fut_oi_chg_pct"] == pytest.approx(1300 / 1200 - 1, abs=1e-5)
    assert c["buildup"] == "long_buildup"
    atm = next(r for r in c["expiries"][0]["strikes"] if r["strike"] == 1000)
    assert atm["ce"]["oi_chg"] == 500 * 10 and atm["pe"]["oi_chg"] == 500 * 10
    # Without a stored session there is no change and no verdict -- never a zero.
    c0 = o.chain(u["ABC"], [NEAR, NEXT], q, NOW, R, None)
    assert c0["buildup"] is None and c0["fut_oi_chg_pct"] is None
    assert atm_none(c0)


def atm_none(c):
    atm = next(r for r in c["expiries"][0]["strikes"] if r["strike"] == 1000)
    return atm["ce"]["oi_chg"] is None


def test_a_stale_leg_gets_no_iv_and_a_thin_expiry_is_kept_out_of_the_term_structure():
    u, q = _quotes(sigma_near=0.25, sigma_next=0.22)
    # Every December strike: no book and no trade today -- a stale print, however
    # plausible the number. PGEL's Dec chain on 2026-11-12 looked exactly like this.
    for k in list(q):
        if "26DEC" in k and (k.endswith("CE") or k.endswith("PE")):
            q[k] = _q(q[k]["last_price"], oi=0, vol=0)
    c = o.chain(u["ABC"], [NEAR, NEXT], q, NOW, R)
    near, nxt = c["expiries"]
    assert near["iv_quality"] == "ok" and near["n_fresh"] == 2 * len(STRIKES)
    assert nxt["n_fresh"] == 0 and nxt["n_iv"] == 0 and nxt["atm_iv"] is None
    assert nxt["iv_quality"] == "thin"
    assert c["term"]["sound"] is False
    assert c["term"]["event_move_pct"] is None and c["term"]["event_flag"] is False
    # A traded-today strike with no book is fresh: its last print is today's.
    q["NFO:ABC26DEC1000CE"] = _q(q["NFO:ABC26DEC1000CE"]["last_price"], oi=500, vol=500)
    c = o.chain(u["ABC"], [NEAR, NEXT], q, NOW, R)
    atm = next(r for r in c["expiries"][1]["strikes"] if r["strike"] == 1000)
    assert atm["ce"]["fresh"] is True and atm["ce"]["iv"] == pytest.approx(0.22, abs=3e-3)
    assert atm["pe"]["fresh"] is False and atm["pe"]["iv"] is None


def test_chain_without_a_future_uses_the_parity_forward():
    u, q = _quotes()
    del q["NFO:ABC26NOVFUT"]
    c = o.chain(u["ABC"], [NEAR], q, NOW, R)
    near = c["expiries"][0]
    assert near["forward_source"] == "parity"
    assert near["forward"] == pytest.approx(1006.0, abs=0.5)
    assert near["atm_iv"] == pytest.approx(0.25, abs=4e-3)


def test_chain_flags_an_event_only_when_it_explains_the_near_variance():
    # 45% near vs 22% next over 11 and 47 days: a results print, clearly.
    u, q = _quotes(sigma_near=0.45, sigma_next=0.22)
    c = o.chain(u["ABC"], [NEAR, NEXT], q, NOW, R)
    assert c["term"]["event_window"] == "near"
    assert c["term"]["event_flag"] is True
    assert c["term"]["event_move_pct"] > 0.05
    # 25% vs 23%: a two-point inversion is term-structure noise, not an event.
    u, q = _quotes(sigma_near=0.25, sigma_next=0.23)
    c = o.chain(u["ABC"], [NEAR, NEXT], q, NOW, R)
    assert c["term"]["event_flag"] is False


def test_flatten_produces_the_stored_row_and_the_strike_rows():
    u, q = _quotes()
    c = o.chain(u["ABC"], [NEAR, NEXT], q, NOW, R)
    row, strikes = o.flatten(c, TODAY, "INE000A01001", NOW, 50, [0.20, 0.21, 0.22] + [0.30] * 20)
    assert set(o.DAILY_COLS) <= set(row)
    assert row["near_atm_iv"] == pytest.approx(0.25, abs=3e-3)
    assert row["iv_hist_n"] == 23 and row["iv_pctile"] == pytest.approx(3 / 23, abs=1e-4)
    assert row["iv_rank"] == pytest.approx((row["near_atm_iv"] - 0.20) / 0.10, abs=0.05)
    assert len(strikes) == 2 * len(STRIKES)
    assert all(len(t) == len(o.STRIKE_COLS) for t in strikes)
    # Under HISTORY_MIN sessions there is no percentile.
    row2, _ = o.flatten(c, TODAY, None, NOW, 50, [0.2] * 5)
    assert row2["iv_pctile"] is None and row2["iv_hist_n"] == 5


def test_session_date_rolls_back_before_the_open_and_over_weekends():
    assert o.session_date(dt.datetime(2026, 11, 12, 11, 0, tzinfo=o.IST)) == dt.date(2026, 11, 12)
    assert o.session_date(dt.datetime(2026, 11, 12, 8, 0, tzinfo=o.IST)) == dt.date(2026, 11, 11)
    assert o.session_date(dt.datetime(2026, 11, 14, 12, 0, tzinfo=o.IST)) == dt.date(2026, 11, 13)  # Saturday
    assert o.session_date(dt.datetime(2026, 11, 16, 8, 0, tzinfo=o.IST)) == dt.date(2026, 11, 13)   # Mon pre-open


def test_stop_vs_move_measures_the_stop_in_sigmas():
    block = {"near_move_1d_pct": 0.02, "near_move_pct": 0.06}
    v = o.stop_vs_move(0.03, block)
    assert v["stop_in_daily_sigmas"] == 1.5 and v["inside_daily_noise"] is False
    assert v["stop_in_expiry_sigmas"] == 0.5 and v["inside_expiry_move"] is True
    assert o.stop_vs_move(0.01, block)["inside_daily_noise"] is True
    assert o.stop_vs_move(None, block) is None and o.stop_vs_move(0.03, None) is None


# -------------------------------------------------------------------- routes
@pytest.fixture
def client(monkeypatch):
    from app.main import app

    u, q = _quotes()
    monkeypatch.setattr(o, "_universe", lambda s: u)
    monkeypatch.setattr(o, "fetch_quotes", lambda keys, s: {k: v for k, v in q.items() if k in keys})
    monkeypatch.setattr(o.dt, "datetime", _FrozenDatetime)
    o._live_cache.clear()
    return TestClient(app)


class _FrozenDatetime(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is None else NOW.astimezone(tz)


def test_options_chain_route_serves_a_live_chain(client):
    r = client.get("/api/options/ABC")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "ABC" and body["kind"] == "stock"
    assert [e["expiry"] for e in body["expiries"]] == [NEAR.isoformat(), NEXT.isoformat()]
    assert body["expiries"][0]["atm_iv"] == pytest.approx(0.25, abs=3e-3)
    assert body["requested"] == body["quoted"]
    assert "labels" in body and "history" in body


def test_options_chain_route_404s_a_name_without_options(client):
    r = client.get("/api/options/NOTLISTED")
    assert r.status_code == 404


def test_options_board_route_always_answers(client):
    r = client.get("/api/options/board")
    assert r.status_code == 200
    body = r.json()
    assert "available" in body and "rows" in body and "indices" in body
    if body["available"]:
        assert body["summary"]["names"] == len(body["rows"])


def test_options_hedge_route_answers(client):
    r = client.get("/api/options/hedge")
    assert r.status_code == 200
    assert "available" in r.json()


# ------------------------------------------------------------ chart overlays
def test_gamma_is_black76_gamma_and_peaks_at_the_forward():
    F, T, sig = 1000.0, 30 / 365, 0.25
    g_atm = o.gamma(F, 1000, T, sig)
    assert g_atm is not None and g_atm > 0
    assert g_atm == pytest.approx(math.exp(0) / math.sqrt(2 * math.pi) / (F * sig * math.sqrt(T)), rel=1e-3)
    assert o.gamma(F, 900, T, sig) < g_atm and o.gamma(F, 1100, T, sig) < g_atm
    assert o.gamma(F, 1000, 0.0, sig) is None and o.gamma(F, 1000, T, None) is None


def test_business_days_skip_weekends_inclusive():
    days = o._business_days(dt.date(2026, 11, 12), dt.date(2026, 11, 17))   # Thu .. Tue
    assert [d.isoformat() for d in days] == ["2026-11-12", "2026-11-13", "2026-11-16", "2026-11-17"]


def test_chart_block_builds_the_cone_markers_and_events(monkeypatch):
    rows = [
        {"trade_date": dt.date(2026, 11, 10), "spot": 1000.0, "near_atm_iv": 0.25, "iv_pctile": None,
         "near_move_1d_pct": 0.0157, "near_move_pct": 0.045, "fut_oi_total": 600_000, "fut_oi_chg_pct": None,
         "fut_px_chg_pct": 0.01, "buildup": None, "near_put_wall": 960.0, "near_call_wall": 1040.0,
         "near_max_pain": 1000.0, "event_flag": False, "event_move_pct": None, "event_window": None,
         "near_expiry": NEAR, "near_dte": 13, "next_expiry": NEXT, "next_dte": 49, "next_move_pct": 0.09,
         "near_rr25": 0.0, "near_pcr_oi": 0.8, "lot": 500, "near_iv_quality": "ok"},
        {"trade_date": dt.date(2026, 11, 11), "spot": 1010.0, "near_atm_iv": 0.30, "iv_pctile": 0.9,
         "near_move_1d_pct": 0.0189, "near_move_pct": 0.05, "fut_oi_total": 660_000, "fut_oi_chg_pct": 0.10,
         "fut_px_chg_pct": 0.01, "buildup": "long_buildup", "near_put_wall": 980.0, "near_call_wall": 1040.0,
         "near_max_pain": 1000.0, "event_flag": True, "event_move_pct": 0.06, "event_window": "near",
         "near_expiry": NEAR, "near_dte": 12, "next_expiry": NEXT, "next_dte": 48, "next_move_pct": 0.09,
         "near_rr25": 0.01, "near_pcr_oi": 0.9, "lot": 500, "near_iv_quality": "ok"},
        {"trade_date": dt.date(2026, 11, 12), "spot": 1020.0, "near_atm_iv": 0.31, "iv_pctile": 0.95,
         "near_move_1d_pct": 0.0195, "near_move_pct": 0.05, "fut_oi_total": 670_000, "fut_oi_chg_pct": 0.015,
         "fut_px_chg_pct": 0.01, "buildup": "long_buildup", "near_put_wall": 980.0, "near_call_wall": 1050.0,
         "near_max_pain": 1000.0, "event_flag": True, "event_move_pct": 0.06, "event_window": "near",
         "near_expiry": NEAR, "near_dte": 11, "next_expiry": NEXT, "next_dte": 47, "next_move_pct": 0.09,
         "near_rr25": 0.01, "near_pcr_oi": 0.9, "lot": 500, "near_iv_quality": "ok"},
    ]
    latest = {**rows[-1], "name": "ABC", "near_forward": 1022.0}
    monkeypatch.setattr(o, "fetch_all", lambda sql, params=None, settings=None: rows)
    monkeypatch.setattr(o, "fetch_one", lambda sql, params=None, settings=None: latest)
    monkeypatch.setattr(o, "strike_profile", lambda name, latest, s: None)
    b = o.chart_block("ABC", dt.date(2026, 11, 1), TODAY, (TODAY, 1020.0), None)
    assert b["available"] and len(b["sessions"]) == 3
    # One event marker for the run that starts on the 11th, not one per flagged day.
    assert [e["time"] for e in b["events"]] == ["2026-11-11"]
    # The cone: anchored on the last bar, +/- move x sqrt(t/T), ending on the expiry.
    cone = b["cone"]
    assert cone["which"] == "near" and cone["expiry"] == NEAR.isoformat()
    assert cone["hi"][0] == {"time": TODAY.isoformat(), "value": 1020.0}
    assert cone["hi"][-1]["time"] == NEAR.isoformat()
    assert cone["hi"][-1]["value"] == pytest.approx(1020 * 1.05, abs=0.01)
    assert cone["lo"][-1]["value"] == pytest.approx(1020 * 0.95, abs=0.01)
    assert all(d["time"] <= NEAR.isoformat() for d in cone["hi"])
    # Near expiry within two days: the cone goes to the next month instead.
    latest2 = {**latest, "near_dte": 1}
    monkeypatch.setattr(o, "fetch_one", lambda sql, params=None, settings=None: latest2)
    b2 = o.chart_block("ABC", None, TODAY, (TODAY, 1020.0), None)
    assert b2["cone"]["which"] == "next" and b2["cone"]["expiry"] == NEXT.isoformat()
    assert b2["cone"]["move_pct"] == 0.09
    # No symbol, or no stored rows: honest absence.
    assert o.chart_block(None, None, TODAY, None, None)["available"] is False
    monkeypatch.setattr(o, "fetch_one", lambda sql, params=None, settings=None: None)
    assert o.chart_block("ABC", None, TODAY, None, None)["available"] is False


def test_history_route_carries_the_options_block():
    from app.main import app

    client = TestClient(app)
    from app.db import fetch_one

    row = fetch_one("SELECT isin FROM mkt.tradeable_universe ORDER BY trade_date DESC, adv_20 DESC NULLS LAST LIMIT 1")
    if not row:
        pytest.skip("no verified security in this database")
    r = client.get(f"/api/history/{row['isin']}")
    assert r.status_code == 200
    body = r.json()
    assert "options" in body and "available" in body["options"]
    if body["options"]["available"]:
        keys = {s["key"] for s in body["series"]}
        assert {"walls", "cone", "iv", "fut_oi"} <= keys
        assert "cone_hi" in body["overlays"] or body["options"]["cone"] is None

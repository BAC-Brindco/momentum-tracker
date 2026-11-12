"""Options analytics over every NSE F&O underlying: implied vol, the expected move,
skew, open-interest positioning and the OI build-up read. Live from Kite, with a
stored daily history so the levels have a percentile.

WHAT THIS IS
------------
The momentum tracker sizes a trade off a stop. Everything on this page is about
putting a FORWARD-looking number next to that stop, where ATR is a backward one:

  implied vol        what the option market charges for the next month of variance.
                     Its percentile against the stored history says whether that is
                     a lot for THIS name.
  expected move      F x sigma x sqrt(T): the one-sigma move to expiry that the ATM
                     straddle implies. A stop inside the one-DAY sigma is noise and
                     will be hit by variance, not by thesis failure.
  skew (25d RR)      IV of the 25-delta put minus the 25-delta call. Rising put skew
                     on a momentum leader is hedging demand: usually late in the move.
  OI build-up        price change x futures OI change, the four-quadrant read every
                     Indian desk uses. A breakout on LONG BUILD-UP (new longs paying
                     up) persists differently from one on SHORT COVERING (shorts
                     leaving).
  OI walls           the call strike and put strike carrying the most open interest,
                     and max pain. Levels the market has paid to defend.
  event in window    an inverted IV term structure (near > next) means the market
                     is pricing an event before the near expiry. Backed out as a
                     single jump variance, it is an earnings-date proxy for a
                     database that has no results calendar.

WHAT THIS IS NOT
----------------
Not a strategy and not a signal: nothing here enters the scan. It is context on the
Snapshot page and a screen of its own (Sensibull / Vtrender style) over the stored
cross-section. Dealer gamma is NOT attempted: NSE publishes no dealer positioning,
and inferring it from OI alone is a guess dressed as a number.

NUMBERS, HONESTLY
-----------------
* IV is Black-76 on a FORWARD, never Black-Scholes on spot. NSE lists WEEKLY index
  options but only MONTHLY index futures, so most index expiries have no matching
  future; spot as the forward biases call IV up and put IV down by the carry
  (NIFTY 2026-09-01: CE 13.56 vs PE 6.88 at the money, where parity demands equal).
  Forward = the matching future when one trades, else the parity forward
  F = K + (C - P) e^{rT} at the strike where |C - P| is smallest, else spot e^{rT}.
* IV solves by BISECTION. Vega collapses deep out of the money and near expiry,
  where Newton diverges. A premium at or under intrinsic has no IV and is reported
  as None, never forced.
* Kite's /quote carries open interest in UNITS (shares), volume in units too, and
  no yesterday's OI. OI change is against the previous session's stored row, so it
  only exists after the first stored day.
* Option turnover is not used anywhere: NSE's figure is notional
  (contracts x lot x (strike + premium)), 35x the premium traded.
"""

from __future__ import annotations

import datetime as dt
import math
import threading
import time
from typing import Any

import structlog
from psycopg.types.json import Jsonb

from app.config import Settings, get_settings
from app.db import connection, fetch_all, fetch_one
from momentum import arbitrage as arb
from momentum import live, macro

log = structlog.get_logger(__name__)

IST = live.IST
INDEX_SPOT = arb.INDEX_SPOT
EXPIRY_TIME = dt.time(15, 30)
YEAR = 365.0
IV_LO, IV_HI = 0.01, 4.0
IV_ITER = 60
# Build-up quadrant: below these the day is "flat" in that dimension.
BUILDUP_OI_TOL = 0.01
BUILDUP_PX_TOL = 0.0025
# A backed-out event move at or above this is flagged. Stocks move ~5-8% on results;
# 2% separates a real event from term-structure noise. Index events are smaller.
EVENT_FLAG = {"stock": 0.02, "index": 0.006}
EVENT_MIN_SHARE = 0.35           # the event must explain this much of the near variance
EVENT_MIN_DTE = 2                # expiry-day and day-before gamma is not an event
IV_GAP_MAX = 0.06                # ATM call vs put IV: 6 vol points, else the expiry is 'thin'
IV_MIN_STRIKES = 3               # strikes with both legs solved for an expiry to count
HISTORY_MIN = 20                 # sessions before a percentile is quoted
LIVE_CACHE_SECONDS = 15          # one live fetch per name serves every viewer this long
BUILDUPS = ("long_buildup", "short_buildup", "long_unwinding", "short_covering", "flat")
BUILDUP_LABEL = {
    "long_buildup": "Long build-up", "short_buildup": "Short build-up",
    "long_unwinding": "Long unwinding", "short_covering": "Short covering", "flat": "Flat",
}

_live_lock = threading.Lock()
_live_cache: dict[str, tuple[float, dict]] = {}
_uni_lock = threading.Lock()
_uni_cache: dict = {"date": None, "val": None}


# ================================================================== pricing
def ncdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def black76(F: float, K: float, T: float, sigma: float, kind: str, r: float) -> float:
    """European option on a forward (Black 1976). kind 'CE' or 'PE'."""
    if T <= 0 or sigma <= 0:
        intrinsic = max(F - K, 0.0) if kind == "CE" else max(K - F, 0.0)
        return math.exp(-r * max(T, 0.0)) * intrinsic
    v = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * v * v) / v
    d2 = d1 - v
    disc = math.exp(-r * T)
    if kind == "CE":
        return disc * (F * ncdf(d1) - K * ncdf(d2))
    return disc * (K * ncdf(-d2) - F * ncdf(-d1))


def delta(F: float, K: float, T: float, sigma: float, kind: str, r: float) -> float | None:
    if T <= 0 or sigma <= 0 or F <= 0 or K <= 0:
        return None
    v = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * v * v) / v
    disc = math.exp(-r * T)
    return disc * ncdf(d1) if kind == "CE" else -disc * ncdf(-d1)


def implied_vol(price: float | None, F: float, K: float, T: float, kind: str,
                r: float) -> float | None:
    """Bisection on Black-76. None when the premium is at or under intrinsic, above
    the IV_HI price, or the inputs make no sense. Deliberately not Newton."""
    if price is None or price <= 0 or F <= 0 or K <= 0 or T <= 0:
        return None
    intrinsic = black76(F, K, T, 0.0, kind, r)
    if price <= intrinsic * (1 + 1e-9) + 1e-9:
        return None
    lo, hi = IV_LO, IV_HI
    if price >= black76(F, K, T, hi, kind, r):
        return None
    if price <= black76(F, K, T, lo, kind, r):
        return lo
    for _ in range(IV_ITER):
        mid = 0.5 * (lo + hi)
        if black76(F, K, T, mid, kind, r) > price:
            hi = mid
        else:
            lo = mid
        if hi - lo < 1e-6:
            break
    return 0.5 * (lo + hi)


def years_to(expiry: dt.date, now: dt.datetime) -> float:
    """Calendar-year fraction to 15:30 IST on the expiry date. Calendar, not
    trading days: IV is quoted against calendar time and so is the expected move."""
    end = dt.datetime.combine(expiry, EXPIRY_TIME, tzinfo=IST)
    return (end - now.astimezone(IST)).total_seconds() / (YEAR * 86400.0)


# ================================================================= universe
def universe(nfo_rows: list[dict], today: dt.date) -> dict[str, dict]:
    """name -> {kind, lot, futures: [...], expiries: {date: [option rows]}} from Kite's
    NFO instrument dump. Expired contracts are dropped; today's are kept until the
    close (see pick_expiries)."""
    out: dict[str, dict] = {}
    for r in nfo_rows:
        it = r.get("instrument_type")
        if it not in ("FUT", "CE", "PE"):
            continue
        try:
            exp = dt.date.fromisoformat(r["expiry"])
        except (KeyError, ValueError):
            continue
        if exp < today:
            continue
        name = r["name"]
        u = out.setdefault(name, {
            "name": name, "kind": "index" if name in INDEX_SPOT else "stock",
            "lot": None, "futures": [], "expiries": {},
        })
        lot = int(float(r.get("lot_size") or 0)) or None
        if lot and not u["lot"]:
            u["lot"] = lot
        if it == "FUT":
            u["futures"].append({"tradingsymbol": r["tradingsymbol"], "expiry": exp, "lot": lot})
        else:
            try:
                strike = float(r["strike"])
            except (KeyError, ValueError, TypeError):
                continue
            if strike <= 0:
                continue
            u["expiries"].setdefault(exp, []).append({
                "tradingsymbol": r["tradingsymbol"], "strike": strike, "kind": it, "lot": lot,
            })
    for u in out.values():
        u["futures"].sort(key=lambda f: f["expiry"])
    return out


def monthly_expiries(expiries: list[dt.date]) -> set[dt.date]:
    """The last listed expiry of each calendar month. For a stock every expiry is
    monthly; for an index this separates the monthly from the weeklies."""
    last: dict[tuple[int, int], dt.date] = {}
    for e in expiries:
        k = (e.year, e.month)
        if k not in last or e > last[k]:
            last[k] = e
    return set(last.values())


def pick_expiries(u: dict, now: dt.datetime) -> list[dt.date]:
    """[near, next]: the nearest live expiry, then the first MONTHLY strictly after
    it. For a stock that is simply the first two months. For an index it is this
    week's expiry (the day/week expected move) and the month (comparable with the
    stocks). An expiry whose 15:30 has passed is no longer live."""
    exps = sorted(e for e in u["expiries"] if years_to(e, now) > 0)
    if not exps:
        return []
    near = exps[0]
    monthly = monthly_expiries(exps)
    later = [e for e in exps if e > near and e in monthly]
    return [near] + later[:1]


def quote_keys(u: dict, expiries: list[dt.date], band: float | None = None,
               centre: float | None = None) -> list[str]:
    """Kite quote keys for one underlying: spot, its futures, and every option of the
    chosen expiries, optionally only strikes within +/-band of centre."""
    keys = [arb.spot_key(u["name"])]
    keys += [f"NFO:{f['tradingsymbol']}" for f in u["futures"][:arb.MAX_EXPIRIES]]
    for e in expiries:
        for o in u["expiries"].get(e, []):
            if band and centre and abs(o["strike"] / centre - 1) > band:
                continue
            keys.append(f"NFO:{o['tradingsymbol']}")
    return keys


# =================================================================== quotes
# Kite's documented /quote limit is 500 instruments, but the request is a GET and the
# server rejects a query string past roughly 13 KB with a bare 400. Option symbols are
# long (NFO:BANKNIFTY26NOV55000CE), so 500 of them is ~14 KB: measured 2026-11-12,
# 450 keys / 12.6 KB passed, 500 / 14.0 KB failed. Batches are cut by bytes as well.
QUERY_BUDGET = 11_000


def batches(keys: list[str], limit: int = arb.QUOTE_BATCH, budget: int = QUERY_BUDGET) -> list[list[str]]:
    out: list[list[str]] = []
    cur: list[str] = []
    size = 0
    for k in keys:
        cost = len(k) + 3                     # "&i=" + the key
        if cur and (len(cur) >= limit or size + cost > budget):
            out.append(cur)
            cur, size = [], 0
        cur.append(k)
        size += cost
    if cur:
        out.append(cur)
    return out


def fetch_quotes(keys: list[str], s: Settings) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i, chunk in enumerate(batches(keys)):
        if i:
            time.sleep(arb.QUOTE_PAUSE)
        out.update(live._call("/quote", s, params=[("i", k) for k in chunk]))
    return out


def _book(q: dict | None) -> dict:
    b = arb._book(q)
    b["prev_close"] = b.pop("close", None)
    if q:
        b["oi_day_high"] = q.get("oi_day_high")
        b["oi_day_low"] = q.get("oi_day_low")
    return b


def _leg_price(b: dict) -> tuple[float | None, bool]:
    """The price IV is solved from, and whether it is FRESH.

    The book mid when both sides stand (that is now); else the last print, but only
    if the strike has traded today (Kite's `volume` is today's). A strike with no
    book and no trade today has a last price that can be days old -- PGEL's Dec
    540 put printed 79.45 against 60.80 at 530 and 24.90 at 560 on 2026-11-12,
    zero OI, and solving that gave a 125% IV that made the whole term structure
    read as a 26% "event". Such a leg keeps its ltp for display and gets no IV."""
    if b["bid"] and b["ask"] and b["ask"] >= b["bid"]:
        return 0.5 * (b["bid"] + b["ask"]), True
    if b["ltp"] and (b["volume"] or 0) > 0:
        return b["ltp"], True
    return None, False


# ================================================================== compute
def _r(v: float | None, d: int = 6) -> float | None:
    return None if v is None or not math.isfinite(v) else round(v, d)


def parity_forward(rows: list[dict], T: float, r: float) -> tuple[float | None, int]:
    """F = K + (C - P) e^{rT} at the strike where |C - P| is smallest, using only
    strikes where both legs have a price. Returns (F, strike count used)."""
    best: tuple[float, float] | None = None
    n = 0
    for row in rows:
        c, p = row["ce"]["px"], row["pe"]["px"]
        if c is None or p is None:
            continue
        n += 1
        gap = abs(c - p)
        if best is None or gap < best[0]:
            best = (gap, row["strike"] + (c - p) * math.exp(r * T))
    return (best[1] if best else None), n


def interpolate(xs: list[float], ys: list[float], x: float) -> float | None:
    """Linear interpolation on sorted xs; None outside the range."""
    pts = sorted((a, b) for a, b in zip(xs, ys) if a is not None and b is not None)
    if len(pts) < 2 or x < pts[0][0] or x > pts[-1][0]:
        return pts[0][1] if (len(pts) == 1 and pts[0][0] == x) else None
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return None


def max_pain(rows: list[dict]) -> float | None:
    """The expiry price that minimises the total payout to option holders: sum over
    strikes of call OI x max(S - K, 0) + put OI x max(K - S, 0), evaluated at each
    listed strike. Prefix sums make it O(n); ties go to the strike nearest the
    middle of the chain. None when fewer than three strikes carry OI."""
    pts = sorted((r["strike"], r["ce"]["oi"] or 0, r["pe"]["oi"] or 0) for r in rows)
    if sum(1 for _, c, p in pts if c or p) < 3:
        return None
    n = len(pts)
    ks = [k for k, _, _ in pts]
    # calls in the money at S: all strikes below S. payout_c(S) = sum_{K<S} oi_c (S - K)
    cum_c = [0.0] * (n + 1)
    cum_ck = [0.0] * (n + 1)
    for i, (k, c, _) in enumerate(pts):
        cum_c[i + 1] = cum_c[i] + c
        cum_ck[i + 1] = cum_ck[i] + c * k
    # puts in the money at S: all strikes above S. payout_p(S) = sum_{K>S} oi_p (K - S)
    suf_p = [0.0] * (n + 1)
    suf_pk = [0.0] * (n + 1)
    for i in range(n - 1, -1, -1):
        k, _, p = pts[i]
        suf_p[i] = suf_p[i + 1] + p
        suf_pk[i] = suf_pk[i + 1] + p * k
    best_k, best_v = None, None
    mid = ks[n // 2]
    for i, S in enumerate(ks):
        pay = (S * cum_c[i] - cum_ck[i]) + (suf_pk[i + 1] - S * suf_p[i + 1])
        if best_v is None or pay < best_v - 1e-9 or (
            abs(pay - best_v) <= 1e-9 and abs(S - mid) < abs(best_k - mid)
        ):
            best_k, best_v = S, pay
    return best_k


def buildup(px_chg: float | None, oi_chg: float | None) -> str | None:
    """The four-quadrant read. price up + OI up = long build-up; price down + OI up =
    short build-up; price down + OI down = long unwinding; price up + OI down = short
    covering. Inside the tolerances in either dimension it is flat."""
    if px_chg is None or oi_chg is None:
        return None
    if abs(oi_chg) < BUILDUP_OI_TOL or abs(px_chg) < BUILDUP_PX_TOL:
        return "flat"
    if oi_chg > 0:
        return "long_buildup" if px_chg > 0 else "short_buildup"
    return "short_covering" if px_chg > 0 else "long_unwinding"


def event_decomposition(iv1: float | None, T1: float | None, iv2: float | None,
                        T2: float | None) -> dict:
    """Split two expiries' total variance into a flat base rate plus one jump.

        V1 = b T1 + E,  V2 = b T2 + E    (event before BOTH expiries)

    gives b = (V2 - V1) / (T2 - T1) and E = V1 - b T1. A positive E is variance the
    near expiry carries that the base rate does not explain: an event priced before
    it. sqrt(E) is the implied one-sigma event move. If instead the near expiry is
    cheap and the next is rich (E < 0), the extra variance sits BETWEEN the two
    expiries: the event is after the near one.

    `event_share` is E over the total variance of the expiry that carries it: how
    much of that expiry's premium the event explains. A two-point inversion over a
    ten-day near expiry reads as a 2% "event" by the arithmetic alone (RELIANCE,
    2026-11-12, no results due), so the flag in `chain` also asks for the event to
    be at least EVENT_MIN_SHARE of the near expiry's variance."""
    none = {"base_iv": None, "event_move_pct": None, "event_window": None, "event_share": None}
    if not (iv1 and iv2 and T1 and T2) or T2 <= T1:
        return none
    V1, V2 = iv1 * iv1 * T1, iv2 * iv2 * T2
    b = (V2 - V1) / (T2 - T1)
    if b > 0:
        E = V1 - b * T1
        if E > 0:
            return {"base_iv": _r(math.sqrt(b), 4), "event_move_pct": _r(math.sqrt(E), 5),
                    "event_window": "near", "event_share": _r(E / V1, 4)}
        # Near is cheap relative to next: the variance between the expiries.
        E2 = V2 - (V1 / T1) * T2
        return {"base_iv": _r(iv1, 4), "event_move_pct": _r(math.sqrt(E2), 5) if E2 > 0 else None,
                "event_window": "next" if E2 > 0 else None,
                "event_share": _r(E2 / V2, 4) if E2 > 0 else None}
    # Near total variance exceeds next: the whole of V1 beyond V2's rate is the event.
    E = V1 - (V2 / T2) * T1
    return {"base_iv": _r(iv2, 4), "event_move_pct": _r(math.sqrt(E), 5) if E > 0 else None,
            "event_window": "near" if E > 0 else None, "event_share": _r(E / V1, 4) if E > 0 else None}


def expiry_block(expiry: dt.date, options: list[dict], quotes: dict, now: dt.datetime,
                 fut_px: float | None, spot: float | None, r: float,
                 prev: dict[float, tuple[float | None, float | None]] | None) -> dict:
    """Everything about one expiry of one underlying, from its quotes. Pure."""
    T = years_to(expiry, now)
    by_strike: dict[float, dict] = {}
    for o in options:
        row = by_strike.setdefault(o["strike"], {"strike": o["strike"], "ce": None, "pe": None})
        b = _book(quotes.get(f"NFO:{o['tradingsymbol']}"))
        px, fresh = _leg_price(b)
        leg = {"px": px, "fresh": fresh, "ltp": b["ltp"], "bid": b["bid"], "ask": b["ask"],
               "oi": b["oi"], "volume": b["volume"], "prev_close": b["prev_close"],
               "quoted": f"NFO:{o['tradingsymbol']}" in quotes}
        row["ce" if o["kind"] == "CE" else "pe"] = leg
    empty = {"px": None, "fresh": False, "ltp": None, "bid": None, "ask": None, "oi": None,
             "volume": None, "prev_close": None, "quoted": False}
    rows = sorted(by_strike.values(), key=lambda x: x["strike"])
    for row in rows:
        row["ce"] = row["ce"] or dict(empty)
        row["pe"] = row["pe"] or dict(empty)

    if fut_px:
        F, source = fut_px, "future"
    else:
        F, _n = parity_forward(rows, T, r)
        source = "parity"
        if F is None and spot:
            F, source = spot * math.exp(r * T), "spot"
    n_quoted = sum(1 for row in rows for k in ("ce", "pe") if row[k]["quoted"])

    # Per-strike IV and delta, each leg on its own price.
    for row in rows:
        for k in ("ce", "pe"):
            leg = row[k]
            iv = implied_vol(leg["px"], F, row["strike"], T, k.upper(), r) if F else None
            leg["iv"] = _r(iv, 5)
            leg["delta"] = _r(delta(F, row["strike"], T, iv, k.upper(), r), 4) if (F and iv) else None
            pv = prev.get(row["strike"]) if prev else None
            if pv is not None:
                p_oi = pv[0] if k == "ce" else pv[1]
                leg["oi_chg"] = (leg["oi"] - p_oi) if (leg["oi"] is not None and p_oi is not None) else None
            else:
                leg["oi_chg"] = None

    # ATM: straddle-average IV interpolated at the forward across the bracketing
    # strikes; the straddle premium at the nearest strike.
    ks = [row["strike"] for row in rows]
    atm_k = min(ks, key=lambda k: abs(k - F)) if (ks and F) else None
    both = [(row["strike"], (row["ce"]["iv"] + row["pe"]["iv"]) / 2) for row in rows
            if row["ce"]["iv"] and row["pe"]["iv"]]
    atm_iv = interpolate([k for k, _ in both], [v for _, v in both], F) if (both and F) else None
    if atm_iv is None and F:
        one = [(row["strike"], row["ce"]["iv"] or row["pe"]["iv"]) for row in rows
               if row["ce"]["iv"] or row["pe"]["iv"]]
        atm_iv = interpolate([k for k, _ in one], [v for _, v in one], F) if one else None
    atm_row = next((row for row in rows if row["strike"] == atm_k), None)
    iv_call = atm_row["ce"]["iv"] if atm_row else None
    iv_put = atm_row["pe"]["iv"] if atm_row else None
    straddle = None
    if atm_row and atm_row["ce"]["px"] and atm_row["pe"]["px"]:
        straddle = atm_row["ce"]["px"] + atm_row["pe"]["px"]
    # QUALITY. Put-call parity forces the call and put IV at one strike to agree when
    # the forward is right, so their gap at the money is a free check on the whole
    # expiry (the F&O pipeline uses the same test on NSE settlement prices). 'ok'
    # needs both ATM legs solved from fresh prices and inside IV_GAP_MAX, plus at
    # least IV_MIN_STRIKES strikes with both legs solved; 'thin' otherwise. A thin
    # expiry keeps its numbers for display but is not used for the term structure.
    iv_gap = abs(iv_call - iv_put) if (iv_call and iv_put) else None
    quality = "ok" if (iv_gap is not None and iv_gap <= IV_GAP_MAX and len(both) >= IV_MIN_STRIKES) else "thin"

    # 25-delta risk reversal, interpolated on each wing's own delta.
    c_pts = [(row["ce"]["delta"], row["ce"]["iv"]) for row in rows
             if row["ce"]["delta"] and row["ce"]["iv"] and 0.02 < row["ce"]["delta"] < 0.98]
    p_pts = [(-row["pe"]["delta"], row["pe"]["iv"]) for row in rows
             if row["pe"]["delta"] and row["pe"]["iv"] and 0.02 < -row["pe"]["delta"] < 0.98]
    iv_c25 = interpolate([d for d, _ in c_pts], [v for _, v in c_pts], 0.25) if len(c_pts) > 1 else None
    iv_p25 = interpolate([d for d, _ in p_pts], [v for _, v in p_pts], 0.25) if len(p_pts) > 1 else None
    rr25 = (iv_p25 - iv_c25) if (iv_c25 is not None and iv_p25 is not None) else None

    call_oi = sum(row["ce"]["oi"] or 0 for row in rows)
    put_oi = sum(row["pe"]["oi"] or 0 for row in rows)
    call_vol = sum(row["ce"]["volume"] or 0 for row in rows)
    put_vol = sum(row["pe"]["volume"] or 0 for row in rows)
    call_chg = [row["ce"]["oi_chg"] for row in rows if row["ce"]["oi_chg"] is not None]
    put_chg = [row["pe"]["oi_chg"] for row in rows if row["pe"]["oi_chg"] is not None]
    call_wall = max(rows, key=lambda row: row["ce"]["oi"] or 0)["strike"] if call_oi else None
    put_wall = max(rows, key=lambda row: row["pe"]["oi"] or 0)["strike"] if put_oi else None

    return {
        "expiry": expiry.isoformat(),
        "dte": (expiry - now.astimezone(IST).date()).days,
        "T": _r(T, 6),
        "forward": _r(F, 2),
        "forward_source": source if F else None,
        "atm_strike": atm_k,
        "atm_iv": _r(atm_iv, 5),
        "iv_call_atm": iv_call,
        "iv_put_atm": iv_put,
        "iv_gap": _r(iv_gap, 5),
        "iv_quality": quality,
        "straddle": _r(straddle, 2),
        "straddle_pct": _r(straddle / F, 5) if (straddle and F) else None,
        "move_pct": _r(atm_iv * math.sqrt(T), 5) if (atm_iv and T > 0) else None,
        "move_1d_pct": _r(atm_iv / math.sqrt(252.0), 5) if atm_iv else None,
        "iv_call_25d": _r(iv_c25, 5),
        "iv_put_25d": _r(iv_p25, 5),
        "rr25": _r(rr25, 5),
        "pcr_oi": _r(put_oi / call_oi, 4) if call_oi else None,
        "pcr_vol": _r(put_vol / call_vol, 4) if call_vol else None,
        "max_pain": max_pain(rows),
        "call_wall": call_wall,
        "put_wall": put_wall,
        "call_oi": call_oi,
        "put_oi": put_oi,
        "call_oi_chg": sum(call_chg) if call_chg else None,
        "put_oi_chg": sum(put_chg) if put_chg else None,
        "n_strikes": len(rows),
        "n_quoted": n_quoted,
        "n_iv": sum(1 for row in rows for k in ("ce", "pe") if row[k]["iv"]),
        "n_fresh": sum(1 for row in rows for k in ("ce", "pe") if row[k]["fresh"]),
        "strikes": rows,
    }


def chain(u: dict, expiries: list[dt.date], quotes: dict, now: dt.datetime, r: float,
          prev: dict | None = None) -> dict:
    """One underlying: spot, futures, the OI build-up read, each expiry's block and
    the term-structure event read. Pure: tested without Kite.

    `prev` is the previous session's stored state for the name:
    {"fut_oi_total": units, "strikes": {(expiry_iso, strike): (ce_oi, pe_oi)}}."""
    name = u["name"]
    sb = _book(quotes.get(arb.spot_key(name)))
    spot = sb["ltp"]
    today = now.astimezone(IST).date()
    futs = []
    fut_oi_total = 0
    any_fut_oi = False
    for f in u["futures"][:arb.MAX_EXPIRIES]:
        fb = _book(quotes.get(f"NFO:{f['tradingsymbol']}"))
        days = (f["expiry"] - today).days
        if fb["oi"] is not None:
            fut_oi_total += fb["oi"]
            any_fut_oi = True
        futs.append({
            "tradingsymbol": f["tradingsymbol"], "expiry": f["expiry"].isoformat(), "days": days,
            "ltp": fb["ltp"], "prev_close": fb["prev_close"], "oi": fb["oi"],
            "oi_contracts": round(fb["oi"] / u["lot"]) if (fb["oi"] and u["lot"]) else None,
            "volume": fb["volume"],
            "basis_ann": _r(arb._ann(fb["ltp"] / spot - 1, days)) if (fb["ltp"] and spot and days > 0) else None,
        })
    near_fut = futs[0] if futs else None
    px_ref = near_fut if (near_fut and near_fut["ltp"] and near_fut["prev_close"]) else sb
    px_chg = (px_ref["ltp"] / px_ref["prev_close"] - 1) if (px_ref["ltp"] and px_ref["prev_close"]) else None
    prev_total = (prev or {}).get("fut_oi_total")
    oi_chg = (fut_oi_total / prev_total - 1) if (any_fut_oi and prev_total) else None

    blocks = []
    fut_by_exp = {f["expiry"]: f for f in futs}
    for e in expiries:
        fut_px = (fut_by_exp.get(e.isoformat()) or {}).get("ltp")
        prev_strikes = None
        if prev and prev.get("strikes"):
            prev_strikes = {k[1]: v for k, v in prev["strikes"].items() if k[0] == e.isoformat()} or None
        blocks.append(expiry_block(e, u["expiries"].get(e, []), quotes, now, fut_px, spot, r,
                                   prev_strikes))
    near = blocks[0] if blocks else None
    nxt = blocks[1] if len(blocks) > 1 else None
    # The term structure is only read off two expiries that both pass the quality
    # gate; a thin next month says nothing about the near one.
    sound = bool(near and nxt and near["iv_quality"] == "ok" and nxt["iv_quality"] == "ok")
    term = event_decomposition(near["atm_iv"], near["T"], nxt["atm_iv"], nxt["T"]) if sound else \
        event_decomposition(None, None, None, None)
    term["sound"] = sound
    term["iv_near"] = near["atm_iv"] if near else None
    term["iv_next"] = nxt["atm_iv"] if nxt else None
    term["slope"] = _r(nxt["atm_iv"] - near["atm_iv"], 5) if (near and nxt and near["atm_iv"] and nxt["atm_iv"]) else None
    term["event_flag"] = bool(
        term["event_move_pct"] and term["event_move_pct"] >= EVENT_FLAG[u["kind"]]
        and (term["event_share"] or 0) >= EVENT_MIN_SHARE
        and near and near["dte"] >= EVENT_MIN_DTE
    )

    return {
        "name": name,
        "kind": u["kind"],
        "lot": u["lot"],
        "spot": {"ltp": spot, "prev_close": sb["prev_close"],
                 "chg_pct": _r(spot / sb["prev_close"] - 1, 5) if (spot and sb["prev_close"]) else None,
                 "quoted": arb.spot_key(name) in quotes},
        "futures": futs,
        "fut_oi_total": fut_oi_total if any_fut_oi else None,
        "fut_oi_prev_total": prev_total,
        "fut_oi_chg_pct": _r(oi_chg, 5),
        "fut_px_chg_pct": _r(px_chg, 5),
        "buildup": buildup(px_chg, oi_chg),
        "expiries": blocks,
        "term": term,
    }


# ============================================================== persistence
DAILY_COLS = [
    "trade_date", "name", "isin", "kind", "lot", "spot", "spot_chg_pct",
    "fut_near_expiry", "fut_near_px", "fut_basis_ann", "fut_oi_near", "fut_oi_total",
    "fut_oi_prev_total", "fut_oi_chg_pct", "fut_px_chg_pct", "buildup",
    "near_expiry", "near_dte", "near_forward", "near_forward_source", "near_atm_strike",
    "near_atm_iv", "near_iv_call", "near_iv_put", "near_iv_gap", "near_iv_quality",
    "near_straddle", "near_straddle_pct",
    "near_move_pct", "near_move_1d_pct", "near_rr25", "near_pcr_oi", "near_pcr_vol",
    "near_max_pain", "near_call_wall", "near_put_wall", "near_call_oi", "near_put_oi",
    "near_call_oi_chg", "near_put_oi_chg", "near_n_iv",
    "next_expiry", "next_dte", "next_atm_iv", "next_iv_quality", "next_rr25", "next_pcr_oi",
    "next_max_pain", "next_move_pct", "next_call_wall", "next_put_wall",
    "iv_slope", "base_iv", "event_move_pct", "event_share", "event_window", "event_flag",
    "iv_pctile", "iv_rank", "iv_hist_n", "quoted", "requested", "as_of",
]
STRIKE_COLS = [
    "trade_date", "name", "expiry", "strike", "ce_px", "ce_oi", "ce_vol", "ce_iv", "ce_delta",
    "pe_px", "pe_oi", "pe_vol", "pe_iv", "pe_delta",
]


def flatten(c: dict, trade_date: dt.date, isin: str | None, as_of: dt.datetime,
            requested: int, hist: list[float] | None) -> tuple[dict, list[tuple]]:
    """One chain -> the option_daily row and its option_strike rows."""
    near = c["expiries"][0] if c["expiries"] else {}
    nxt = c["expiries"][1] if len(c["expiries"]) > 1 else {}
    fut = c["futures"][0] if c["futures"] else {}
    iv = near.get("atm_iv")
    pct = rank = None
    n_hist = len(hist or [])
    if iv is not None and n_hist >= HISTORY_MIN:
        pct = sum(1 for h in hist if h < iv) / n_hist
        lo, hi = min(hist), max(hist)
        rank = (iv - lo) / (hi - lo) if hi > lo else None
    quoted = sum(e.get("n_quoted", 0) for e in c["expiries"]) + (1 if c["spot"]["quoted"] else 0)
    row = {
        "trade_date": trade_date, "name": c["name"], "isin": isin, "kind": c["kind"], "lot": c["lot"],
        "spot": c["spot"]["ltp"], "spot_chg_pct": c["spot"]["chg_pct"],
        "fut_near_expiry": fut.get("expiry"), "fut_near_px": fut.get("ltp"),
        "fut_basis_ann": fut.get("basis_ann"), "fut_oi_near": fut.get("oi"),
        "fut_oi_total": c["fut_oi_total"], "fut_oi_prev_total": c["fut_oi_prev_total"],
        "fut_oi_chg_pct": c["fut_oi_chg_pct"], "fut_px_chg_pct": c["fut_px_chg_pct"],
        "buildup": c["buildup"],
        "near_expiry": near.get("expiry"), "near_dte": near.get("dte"),
        "near_forward": near.get("forward"), "near_forward_source": near.get("forward_source"),
        "near_atm_strike": near.get("atm_strike"), "near_atm_iv": iv,
        "near_iv_call": near.get("iv_call_atm"), "near_iv_put": near.get("iv_put_atm"),
        "near_iv_gap": near.get("iv_gap"), "near_iv_quality": near.get("iv_quality"),
        "near_straddle": near.get("straddle"), "near_straddle_pct": near.get("straddle_pct"),
        "near_move_pct": near.get("move_pct"), "near_move_1d_pct": near.get("move_1d_pct"),
        "near_rr25": near.get("rr25"), "near_pcr_oi": near.get("pcr_oi"),
        "near_pcr_vol": near.get("pcr_vol"), "near_max_pain": near.get("max_pain"),
        "near_call_wall": near.get("call_wall"), "near_put_wall": near.get("put_wall"),
        "near_call_oi": near.get("call_oi"), "near_put_oi": near.get("put_oi"),
        "near_call_oi_chg": near.get("call_oi_chg"), "near_put_oi_chg": near.get("put_oi_chg"),
        "near_n_iv": near.get("n_iv"),
        "next_expiry": nxt.get("expiry"), "next_dte": nxt.get("dte"),
        "next_atm_iv": nxt.get("atm_iv"), "next_iv_quality": nxt.get("iv_quality"),
        "next_rr25": nxt.get("rr25"),
        "next_pcr_oi": nxt.get("pcr_oi"), "next_max_pain": nxt.get("max_pain"),
        "next_move_pct": nxt.get("move_pct"), "next_call_wall": nxt.get("call_wall"),
        "next_put_wall": nxt.get("put_wall"),
        "iv_slope": c["term"]["slope"], "base_iv": c["term"]["base_iv"],
        "event_move_pct": c["term"]["event_move_pct"], "event_share": c["term"]["event_share"],
        "event_window": c["term"]["event_window"], "event_flag": c["term"]["event_flag"],
        "iv_pctile": _r(pct, 4), "iv_rank": _r(rank, 4), "iv_hist_n": n_hist,
        "quoted": quoted, "requested": requested, "as_of": as_of,
    }
    strikes: list[tuple] = []
    for e in c["expiries"]:
        for srow in e["strikes"]:
            ce, pe = srow["ce"], srow["pe"]
            if not (ce["quoted"] or pe["quoted"]):
                continue
            strikes.append((trade_date, c["name"], dt.date.fromisoformat(e["expiry"]), srow["strike"],
                            ce["px"], ce["oi"], ce["volume"], ce["iv"], ce["delta"],
                            pe["px"], pe["oi"], pe["volume"], pe["iv"], pe["delta"]))
    return row, strikes


def prev_session(trade_date: dt.date, s: Settings) -> tuple[dt.date | None, dict[str, dict]]:
    """The last stored session before trade_date: futures OI and per-strike OI per
    name, so today's change has something to be against."""
    d = fetch_one("SELECT max(trade_date) AS d FROM momentum.option_daily WHERE trade_date < %s",
                  (trade_date,), settings=s)
    if not d or not d["d"]:
        return None, {}
    pd = d["d"]
    out: dict[str, dict] = {}
    for r in fetch_all("SELECT name, fut_oi_total FROM momentum.option_daily WHERE trade_date = %s",
                       (pd,), settings=s):
        out[r["name"]] = {"fut_oi_total": r["fut_oi_total"], "strikes": {}}
    for r in fetch_all("SELECT name, expiry, strike, ce_oi, pe_oi FROM momentum.option_strike "
                       "WHERE trade_date = %s", (pd,), settings=s):
        out.setdefault(r["name"], {"fut_oi_total": None, "strikes": {}})["strikes"][
            (r["expiry"].isoformat(), float(r["strike"]))] = (r["ce_oi"], r["pe_oi"])
    return pd, out


def iv_history(names: list[str], before: dt.date, s: Settings, sessions: int = 252) -> dict[str, list[float]]:
    rows = fetch_all(
        """
        SELECT name, near_atm_iv FROM (
            SELECT name, near_atm_iv,
                   row_number() OVER (PARTITION BY name ORDER BY trade_date DESC) AS k
              FROM momentum.option_daily
             WHERE trade_date < %s AND name = ANY(%s) AND near_atm_iv IS NOT NULL) t
         WHERE k <= %s
        """, (before, names, sessions), settings=s)
    out: dict[str, list[float]] = {}
    for r in rows:
        out.setdefault(r["name"], []).append(float(r["near_atm_iv"]))
    return out


def isin_map(s: Settings) -> dict[str, str]:
    rows = fetch_all("SELECT isin, symbol FROM mkt.instrument WHERE is_equity", settings=s)
    return {r["symbol"]: r["isin"] for r in rows}


def persist(trade_date: dt.date, rows: list[dict], strikes: list[tuple], meta: dict,
            s: Settings) -> None:
    """Replace the date's rows (an intraday refresh overwrites the same date), keep the
    strike detail for a few sessions and the daily summary for two years."""
    with connection(s, writable=True) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM momentum.option_daily WHERE trade_date = %s", (trade_date,))
        with cur.copy(f"COPY momentum.option_daily ({', '.join(DAILY_COLS)}) FROM STDIN") as cp:
            for r in rows:
                cp.write_row(tuple(r[c] for c in DAILY_COLS))
        cur.execute("DELETE FROM momentum.option_strike WHERE trade_date = %s", (trade_date,))
        with cur.copy(f"COPY momentum.option_strike ({', '.join(STRIKE_COLS)}) FROM STDIN") as cp:
            for t in strikes:
                cp.write_row(t)
        cur.execute(
            """
            DELETE FROM momentum.option_strike WHERE trade_date < (
                SELECT min(trade_date) FROM (
                    SELECT DISTINCT trade_date FROM momentum.option_strike
                     ORDER BY trade_date DESC LIMIT %s) k)
            """, (s.options_strike_sessions,))
        cur.execute(
            """
            DELETE FROM momentum.option_daily WHERE trade_date < (
                SELECT min(trade_date) FROM (
                    SELECT DISTINCT trade_date FROM momentum.option_daily
                     ORDER BY trade_date DESC LIMIT %s) k)
            """, (s.options_history_sessions,))
        cur.execute(
            """
            INSERT INTO momentum.option_run (trade_date, computed_at, names, quoted, requested,
                                             fetch_ms, intraday, detail)
            VALUES (%s, now(), %s, %s, %s, %s, %s, %s)
            ON CONFLICT (trade_date) DO UPDATE SET computed_at = now(), names = EXCLUDED.names,
                quoted = EXCLUDED.quoted, requested = EXCLUDED.requested,
                fetch_ms = EXCLUDED.fetch_ms, intraday = EXCLUDED.intraday, detail = EXCLUDED.detail
            """,
            (trade_date, meta["names"], meta["quoted"], meta["requested"], meta["fetch_ms"],
             meta["intraday"], Jsonb({k: v for k, v in meta.items() if k != "trade_date"})))


# ==================================================================== runs
def _universe(s: Settings) -> dict[str, dict]:
    today = dt.datetime.now(IST).date()
    with _uni_lock:
        if _uni_cache["date"] == today:
            return _uni_cache["val"]
    u = universe(macro._dump("NFO", s), today)
    with _uni_lock:
        _uni_cache.update(date=today, val=u)
    return u


def session_date(now: dt.datetime) -> dt.date:
    """The session a quote belongs to. Kite's quotes after the close, through the
    night and before 09:15 are the previous session's closing state; a run at 08:00
    on Tuesday describes Monday."""
    now = now.astimezone(IST)
    d = now.date()
    if now.time() < dt.time(9, 15):
        d -= dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def run(s: Settings | None = None, band: float | None = None, names: list[str] | None = None,
        persist_rows: bool = True, intraday: bool | None = None) -> dict:
    """The sweep: every F&O underlying (or `names`), near + next expiry, all strikes
    (or those within +/-band of the forward), one Kite /quote pass, then compute and
    store. ~30k keys in ~60 batches, about 70 s, for the full universe."""
    s = s or get_settings()
    now = dt.datetime.now(IST)
    today = session_date(now)
    uni = _universe(s)
    picked = {n: u for n, u in uni.items() if (not names or n in names)}
    plan: dict[str, list[dt.date]] = {n: pick_expiries(u, now) for n, u in picked.items()}
    plan = {n: e for n, e in plan.items() if e}

    t0 = time.monotonic()
    # Stage 1 when a band is asked for: spot + futures first, so the band has a centre.
    centres: dict[str, float] = {}
    if band:
        k1 = sorted({k for n in plan for k in quote_keys(picked[n], [])})
        q1 = fetch_quotes(k1, s)
        for n in plan:
            b = _book(q1.get(arb.spot_key(n)))
            if b["ltp"]:
                centres[n] = b["ltp"]
    keys = sorted({k for n, e in plan.items()
                   for k in quote_keys(picked[n], e, band, centres.get(n))})
    quotes = fetch_quotes(keys, s)
    fetch_ms = round(1000 * (time.monotonic() - t0))
    log.info("options_sweep", names=len(plan), keys=len(keys), quoted=len(quotes), ms=fetch_ms,
             band=band)

    prev_date, prev = prev_session(today, s) if persist_rows else (None, {})
    hist = iv_history(list(plan), today, s) if persist_rows else {}
    imap = isin_map(s) if persist_rows else {}
    rows: list[dict] = []
    strikes: list[tuple] = []
    chains: dict[str, dict] = {}
    for n, e in plan.items():
        c = chain(picked[n], e, quotes, now, s.options_rate, prev.get(n))
        chains[n] = c
        row, st = flatten(c, today, imap.get(n), now, len(quote_keys(picked[n], e)), hist.get(n))
        rows.append(row)
        strikes.extend(st)
    meta = {
        "trade_date": today.isoformat(), "names": len(rows), "quoted": len(quotes),
        "requested": len(keys), "fetch_ms": fetch_ms, "band": band,
        "intraday": live.market_state(now) == "open" if intraday is None else intraday,
        "prev_session": prev_date.isoformat() if prev_date else None,
        "as_of": now.isoformat(timespec="seconds"),
    }
    if persist_rows:
        persist(today, rows, strikes, meta, s)
    return {"meta": meta, "rows": rows, "chains": chains, "strike_rows": len(strikes)}


# ============================================================== live, per name
def resolve_name(symbol_or_isin: str, s: Settings) -> str | None:
    """An F&O underlying from a tracker symbol or ISIN. Kite's NFO `name` is the NSE
    symbol (BAJAJ-AUTO, M&M), which is also mkt.instrument.symbol."""
    key = symbol_or_isin.strip().upper()
    uni = _universe(s)
    if key in uni:
        return key
    row = fetch_one("SELECT symbol FROM mkt.instrument WHERE isin = %s OR symbol = %s LIMIT 1",
                    (key, key), settings=s)
    if row and row["symbol"] in uni:
        return row["symbol"]
    return None


def history_for(name: str, s: Settings, sessions: int = 60) -> dict:
    rows = fetch_all(
        """
        SELECT trade_date, near_atm_iv, near_pcr_oi, fut_oi_total, near_rr25, spot, near_max_pain
          FROM momentum.option_daily WHERE name = %s ORDER BY trade_date DESC LIMIT %s
        """, (name, sessions), settings=s)
    rows.reverse()
    return {
        "dates": [r["trade_date"].isoformat() for r in rows],
        "atm_iv": [r["near_atm_iv"] for r in rows],
        "pcr_oi": [r["near_pcr_oi"] for r in rows],
        "fut_oi": [r["fut_oi_total"] for r in rows],
        "rr25": [r["near_rr25"] for r in rows],
        "spot": [r["spot"] for r in rows],
        "max_pain": [r["near_max_pain"] for r in rows],
    }


def live_chain(name: str, s: Settings | None = None) -> dict:
    """The full chain of one underlying now: near + next expiry, every strike, one
    /quote call. Cached LIVE_CACHE_SECONDS per name. OI change is against the last
    stored session; the stored summary row supplies the IV percentile."""
    s = s or get_settings()
    with _live_lock:
        hit = _live_cache.get(name)
        if hit and time.monotonic() - hit[0] < LIVE_CACHE_SECONDS:
            return hit[1]
    uni = _universe(s)
    u = uni.get(name)
    if not u:
        raise KeyError(name)
    now = dt.datetime.now(IST)
    exps = pick_expiries(u, now)
    keys = quote_keys(u, exps)
    t0 = time.monotonic()
    quotes = fetch_quotes(keys, s)
    today = session_date(now)
    # The stored side is context (yesterday's OI, the percentile, the history). A
    # database that is down or not yet migrated must not take the live chain with it.
    _pd, prev, stored, hist, db_error = None, {}, None, None, None
    try:
        _pd, prev = prev_session(today + dt.timedelta(days=1), s)
        # prev_session(today + 1) returns today's stored row when the EOD sweep has
        # run; during the session the latest stored row IS the previous close, which
        # is what intraday OI change is measured against. After the EOD run it would
        # be today's own row, so step back to the session before it.
        if _pd == today:
            _pd, prev = prev_session(today, s)
        stored = fetch_one("SELECT * FROM momentum.option_daily WHERE name = %s "
                           "ORDER BY trade_date DESC LIMIT 1", (name,), settings=s)
        hist = history_for(name, s)
    except Exception as exc:  # noqa: BLE001 -- pool timeout, missing table
        db_error = type(exc).__name__
        log.warning("options_live_no_store", name=name, error=db_error)
    c = chain(u, exps, quotes, now, s.options_rate, prev.get(name))
    out = {
        **c,
        "as_of": now.isoformat(timespec="seconds"),
        "market": live.market_state(now),
        "quoted": len(quotes), "requested": len(keys),
        "fetch_ms": round(1000 * (time.monotonic() - t0)),
        "prev_session": _pd.isoformat() if _pd else None,
        "stored": _public(stored) if stored else None,
        "history": hist,
        "store_error": db_error,
        "labels": BUILDUP_LABEL,
    }
    with _live_lock:
        _live_cache[name] = (time.monotonic(), out)
    return out


def _public(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if isinstance(v, (dt.date, dt.datetime)):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


# ================================================================== serving
def for_symbol(symbol: str | None, s: Settings | None = None) -> dict | None:
    """The Snapshot block: the latest stored summary row for a name, or None when the
    name has no listed options or the sweep has not run."""
    if not symbol:
        return None
    s = s or get_settings()
    try:
        row = fetch_one("SELECT * FROM momentum.option_daily WHERE name = %s ORDER BY trade_date DESC LIMIT 1",
                        (symbol.upper(),), settings=s)
    except Exception as exc:  # noqa: BLE001 -- migration 017 not applied yet
        log.warning("option_table_unavailable", error=type(exc).__name__)
        return None
    if not row:
        return None
    out = _public(row)
    out["buildup_label"] = BUILDUP_LABEL.get(row["buildup"] or "", None)
    return out


def stop_vs_move(stop_pct: float | None, block: dict | None) -> dict | None:
    """Where the trade's stop sits against what the option market prices: the
    one-day sigma and the one-sigma move to the near expiry. Both as fractions of
    price, so a 3% stop against a 2.1% daily sigma reads as 1.4 daily sigmas."""
    if not block or stop_pct is None or stop_pct <= 0:
        return None
    d1, de = block.get("near_move_1d_pct"), block.get("near_move_pct")
    return {
        "stop_pct": _r(stop_pct, 5),
        "move_1d_pct": d1, "move_expiry_pct": de,
        "stop_in_daily_sigmas": _r(stop_pct / d1, 2) if d1 else None,
        "stop_in_expiry_sigmas": _r(stop_pct / de, 2) if de else None,
        "inside_daily_noise": (stop_pct < d1) if d1 else None,
        "inside_expiry_move": (stop_pct < de) if de else None,
    }


def board(s: Settings | None = None) -> dict:
    """The cross-section: the latest stored row for every underlying, tagged with
    membership of the latest official shortlist, plus the index block and counts."""
    s = s or get_settings()
    try:
        latest = fetch_one("SELECT max(trade_date) AS d FROM momentum.option_daily", settings=s)
    except Exception as exc:  # noqa: BLE001
        log.warning("option_table_unavailable", error=type(exc).__name__)
        return {"available": False, "reason": "momentum.option_daily missing: run `momentum migrate`",
                "rows": [], "indices": [], "summary": None, "as_of": None}
    if not latest or not latest["d"]:
        return {"available": False, "reason": "no options sweep stored yet: run `momentum options`",
                "rows": [], "indices": [], "summary": None, "as_of": None}
    d = latest["d"]
    rows = fetch_all("SELECT * FROM momentum.option_daily WHERE trade_date = %s ORDER BY name",
                     (d,), settings=s)
    run_row = fetch_one("SELECT * FROM momentum.option_run WHERE trade_date = %s", (d,), settings=s)
    scan = fetch_one("SELECT max(trade_date) AS d FROM momentum.scan_run WHERE status = 'success'",
                     settings=s)
    short: dict[str, int] = {}
    if scan and scan["d"]:
        for r in fetch_all("SELECT isin, rank FROM momentum.candidate WHERE trade_date = %s",
                           (scan["d"],), settings=s):
            short[r["isin"]] = r["rank"]
    out_rows, indices = [], []
    counts = {b: 0 for b in BUILDUPS}
    for r in rows:
        p = _public(r)
        p["shortlist_rank"] = short.get(r["isin"]) if r["isin"] else None
        p["buildup_label"] = BUILDUP_LABEL.get(r["buildup"] or "", None)
        (indices if r["kind"] == "index" else out_rows).append(p)
        if r["buildup"] in counts:
            counts[r["buildup"]] += 1
    ivs = [r["near_atm_iv"] for r in rows if r["kind"] == "stock" and r["near_atm_iv"]]
    ivs.sort()
    summary = {
        "names": len(out_rows), "indices": len(indices),
        "buildup_counts": counts,
        "event_flags": sum(1 for r in rows if r["event_flag"]),
        "with_pctile": sum(1 for r in rows if r["iv_pctile"] is not None),
        "median_stock_iv": ivs[len(ivs) // 2] if ivs else None,
        "shortlist_covered": sum(1 for r in out_rows if r["shortlist_rank"] is not None),
        "shortlist_size": len(short),
        "intraday": run_row["intraday"] if run_row else None,
        "computed_at": run_row["computed_at"].isoformat() if run_row else None,
    }
    return {
        "available": True, "as_of": d.isoformat(), "scan_date": scan["d"].isoformat() if scan and scan["d"] else None,
        "rows": out_rows, "indices": indices, "summary": summary, "labels": BUILDUP_LABEL,
        "event_flag_at": EVENT_FLAG,
    }


def hedge(s: Settings | None = None, index: str = "NIFTY") -> dict:
    """What it costs to put a NIFTY put under the shortlist. Beta-weighted notional
    from the official scan's sizing and the factor job's raw beta (1.0 where the
    factor job has none), converted to index lots, priced off the stored monthly
    chain: an at-the-money put and one about 5% out of the money."""
    s = s or get_settings()
    try:
        scan = fetch_one("SELECT max(trade_date) AS d FROM momentum.scan_run WHERE status = 'success'",
                         settings=s)
        if not scan or not scan["d"]:
            return {"available": False, "reason": "no scan"}
        cands = fetch_all(
            """
            SELECT c.isin, c.symbol, c.position_value, c.shares, f.raw->>'beta' AS beta
              FROM momentum.candidate c
              LEFT JOIN momentum.factor_detail f ON f.isin = c.isin
             WHERE c.trade_date = %s
            """, (scan["d"],), settings=s)
    except Exception as exc:  # noqa: BLE001 -- a table from a later migration missing
        log.warning("option_hedge_unavailable", error=type(exc).__name__)
        return {"available": False, "reason": f"store unavailable ({type(exc).__name__})"}
    book = sum(float(c["position_value"] or 0) for c in cands)
    beta_notional = 0.0
    with_beta = 0
    for c in cands:
        b = float(c["beta"]) if c["beta"] not in (None, "", "null") else None
        if b is not None:
            with_beta += 1
        beta_notional += float(c["position_value"] or 0) * (b if b is not None else 1.0)
    idx = fetch_one("SELECT * FROM momentum.option_daily WHERE name = %s ORDER BY trade_date DESC LIMIT 1",
                    (index,), settings=s)
    if not idx or not idx["spot"] or not idx["lot"]:
        return {"available": False, "reason": f"no stored {index} chain", "book_value": book}
    # The monthly expiry: `next` for an index whose near is a weekly, else near.
    expiry = idx["next_expiry"] or idx["near_expiry"]
    strikes = fetch_all(
        "SELECT strike, pe_px, pe_iv, pe_delta FROM momentum.option_strike "
        "WHERE trade_date = %s AND name = %s AND expiry = %s AND pe_px IS NOT NULL ORDER BY strike",
        (idx["trade_date"], index, expiry), settings=s)
    spot, lot = float(idx["spot"]), int(idx["lot"])
    lots = beta_notional / (spot * lot) if spot and lot else 0.0
    dte = (expiry - idx["trade_date"]).days if expiry else None

    def leg(target: float) -> dict | None:
        if not strikes:
            return None
        row = min(strikes, key=lambda r: abs(float(r["strike"]) - target))
        px = float(row["pe_px"])
        cost = px * lot * round(lots)
        return {
            "strike": float(row["strike"]), "premium": px, "iv": row["pe_iv"], "delta": row["pe_delta"],
            "lots": round(lots), "cost": _r(cost, 0),
            "cost_pct_book": _r(cost / book, 5) if book else None,
            "cost_ann_pct_book": _r(cost / book * YEAR / dte, 4) if (book and dte) else None,
            "protects_below_pct": _r(float(row["strike"]) / spot - 1, 4),
        }
    return {
        "available": True, "index": index, "as_of": idx["trade_date"].isoformat(),
        "scan_date": scan["d"].isoformat(), "expiry": expiry.isoformat() if expiry else None,
        "dte": dte, "spot": spot, "lot": lot,
        "book_value": _r(book, 0), "beta_notional": _r(beta_notional, 0),
        "book_beta": _r(beta_notional / book, 3) if book else None,
        "names": len(cands), "with_beta": with_beta,
        "lots_exact": _r(lots, 2),
        "atm_put": leg(spot), "otm_put": leg(spot * 0.95),
        "index_iv": idx["next_atm_iv"] or idx["near_atm_iv"],
    }


# ============================================================ chart overlays
# What the price chart draws from the stored sweep (momentum/history.py calls this).
# Vtrender's "Spectrum" puts option positioning on the price axis -- CE and PE walls as
# levels, their OI change, a net-OI histogram -- and its gamma pages draw a density of
# sensitivity across strikes with +/-1 sigma bands. Those pages give no formulas; the
# constructions below are this project's own and are labelled as such in the UI.

def _business_days(a: dt.date, b: dt.date) -> list[dt.date]:
    out = []
    d = a
    while d <= b:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def gamma(F: float, K: float, T: float, sigma: float | None) -> float | None:
    """Black-76 gamma, undiscounted: phi(d1) / (F sigma sqrt(T)). Per unit of underlying."""
    if not (F > 0 and K > 0 and T > 0 and sigma and sigma > 0):
        return None
    v = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * v * v) / v
    return math.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi) / (F * v)


def strike_profile(name: str, latest: dict, s: Settings) -> dict | None:
    """Per-strike OI, OI change and gamma density for the near expiry of the latest
    stored session: the Spectrum-style map. Gamma density per strike is
    (call OI x gamma_c + put OI x gamma_p) x F^2 / 100 -- rupees of delta that appear
    per 1% move, i.e. how hard the hedging pull is at that strike. Its peak is where
    sensitivity concentrates; the lean is the share of density above spot."""
    expiry = latest.get("near_expiry")
    d = latest["trade_date"]
    if not expiry:
        return None
    rows = fetch_all(
        "SELECT strike, ce_oi, pe_oi, ce_iv, pe_iv FROM momentum.option_strike "
        "WHERE trade_date = %s AND name = %s AND expiry = %s ORDER BY strike",
        (d, name, expiry), settings=s)
    if not rows:
        return None
    prev_d = fetch_one("SELECT max(trade_date) AS d FROM momentum.option_strike WHERE name = %s "
                       "AND trade_date < %s", (name, d), settings=s)
    prev: dict[float, tuple] = {}
    if prev_d and prev_d["d"]:
        for r in fetch_all("SELECT strike, ce_oi, pe_oi FROM momentum.option_strike WHERE trade_date = %s "
                           "AND name = %s AND expiry = %s", (prev_d["d"], name, expiry), settings=s):
            prev[float(r["strike"])] = (r["ce_oi"], r["pe_oi"])
    F = float(latest.get("near_forward") or latest.get("spot") or 0)
    T = max((latest.get("near_dte") or 0), 0.5) / YEAR
    spot = float(latest.get("spot") or F)
    strikes = []
    total_density = 0.0
    above = 0.0
    for r in rows:
        k = float(r["strike"])
        c_oi, p_oi = r["ce_oi"] or 0, r["pe_oi"] or 0
        gc = gamma(F, k, T, r["ce_iv"])
        gp = gamma(F, k, T, r["pe_iv"])
        dens = None
        if gc is not None or gp is not None:
            dens = ((c_oi * (gc or 0)) + (p_oi * (gp or 0))) * F * F / 100.0
            total_density += dens
            if k > spot:
                above += dens
        pv = prev.get(k)
        strikes.append({
            "strike": k, "call_oi": c_oi, "put_oi": p_oi,
            "call_chg": (c_oi - pv[0]) if (pv and pv[0] is not None) else None,
            "put_chg": (p_oi - pv[1]) if (pv and pv[1] is not None) else None,
            "net_oi": c_oi - p_oi,
            "gamma_density": _r(dens, 0),
        })
    peak = max((x for x in strikes if x["gamma_density"]), key=lambda x: x["gamma_density"], default=None)
    return {
        "expiry": expiry.isoformat() if hasattr(expiry, "isoformat") else expiry,
        "trade_date": d.isoformat(),
        "prev_date": prev_d["d"].isoformat() if (prev_d and prev_d["d"]) else None,
        "spot": spot, "forward": F, "lot": latest.get("lot"),
        "max_pain": latest.get("near_max_pain"),
        "call_wall": latest.get("near_call_wall"), "put_wall": latest.get("near_put_wall"),
        "gamma_peak": peak["strike"] if peak else None,
        "gamma_lean_above": _r(above / total_density, 3) if total_density else None,
        "total_density": _r(total_density, 0),
        "strikes": strikes,
    }


def chart_block(symbol: str | None, date_from: dt.date | None, date_to: dt.date,
                anchor: tuple[dt.date, float] | None, s: Settings) -> dict:
    """Everything the price chart needs from the sweep for one name.

    sessions  one entry per stored session inside the window (markers, tooltip, panes)
    cone      the +/-1 sigma expected-move band from the last bar to the near expiry
              (the next one when the near is within two days), as business-day points
    events    the first session of each run of event flags, for a marker
    profile   the near expiry's strike map (see strike_profile)
    """
    none = {"available": False, "sessions": [], "cone": None, "events": [], "profile": None,
            "latest": None}
    if not symbol:
        return none
    try:
        rows = fetch_all(
            """
            SELECT trade_date, spot, near_atm_iv, iv_pctile, near_move_1d_pct, near_move_pct,
                   fut_oi_total, fut_oi_chg_pct, fut_px_chg_pct, buildup, near_put_wall,
                   near_call_wall, near_max_pain, event_flag, event_move_pct, event_window,
                   near_expiry, near_dte, next_expiry, next_dte, next_move_pct,
                   near_rr25, near_pcr_oi, lot, near_iv_quality
              FROM momentum.option_daily
             WHERE name = %s AND trade_date <= %s AND trade_date >= coalesce(%s, date '1900-01-01')
             ORDER BY trade_date
            """, (symbol, date_to + dt.timedelta(days=1), date_from), settings=s)
        latest = fetch_one("SELECT * FROM momentum.option_daily WHERE name = %s ORDER BY trade_date DESC LIMIT 1",
                           (symbol,), settings=s)
    except Exception as exc:  # noqa: BLE001 -- table missing, store down
        log.warning("options_chart_unavailable", name=symbol, error=type(exc).__name__)
        return none
    if not latest:
        return none

    sessions = []
    events = []
    prev_flag = False
    for r in rows:
        t = r["trade_date"].isoformat()
        sessions.append({
            "time": t,
            "atm_iv": r["near_atm_iv"], "iv_pctile": r["iv_pctile"], "iv_quality": r["near_iv_quality"],
            "move_1d_pct": r["near_move_1d_pct"], "move_pct": r["near_move_pct"],
            "fut_oi": r["fut_oi_total"],
            "fut_oi_contracts": round(r["fut_oi_total"] / r["lot"]) if (r["fut_oi_total"] and r["lot"]) else None,
            "fut_oi_chg_pct": r["fut_oi_chg_pct"], "fut_px_chg_pct": r["fut_px_chg_pct"],
            "buildup": r["buildup"],
            "put_wall": r["near_put_wall"], "call_wall": r["near_call_wall"], "max_pain": r["near_max_pain"],
            "pcr_oi": r["near_pcr_oi"], "rr25": r["near_rr25"],
            "event_flag": bool(r["event_flag"]), "event_move_pct": r["event_move_pct"],
            "event_window": r["event_window"],
            "near_expiry": r["near_expiry"].isoformat() if r["near_expiry"] else None,
        })
        if r["event_flag"] and not prev_flag:
            events.append({"time": t, "move_pct": r["event_move_pct"], "window": r["event_window"],
                           "expiry": r["near_expiry"].isoformat() if r["near_expiry"] else None})
        prev_flag = bool(r["event_flag"])

    cone = None
    if anchor:
        a_date, a_close = anchor
        use_next = bool(latest["near_dte"] is not None and latest["near_dte"] < 2 and latest["next_expiry"])
        expiry = latest["next_expiry"] if use_next else latest["near_expiry"]
        move = latest["next_move_pct"] if use_next else latest["near_move_pct"]
        if expiry and move and expiry > a_date:
            span = (expiry - a_date).days
            hi, lo = [], []
            for d in _business_days(a_date, expiry):
                frac = (d - a_date).days / span
                hi.append({"time": d.isoformat(), "value": round(a_close * (1 + move * math.sqrt(frac)), 2)})
                lo.append({"time": d.isoformat(), "value": round(a_close * (1 - move * math.sqrt(frac)), 2)})
            cone = {"from": a_date.isoformat(), "expiry": expiry.isoformat(), "move_pct": move,
                    "anchor": a_close, "hi": hi, "lo": lo,
                    "which": "next" if use_next else "near"}

    try:
        profile = strike_profile(symbol, latest, s)
    except Exception as exc:  # noqa: BLE001
        log.warning("options_profile_failed", name=symbol, error=repr(exc))
        profile = None

    return {
        "available": True,
        "as_of": latest["trade_date"].isoformat(),
        "sessions": sessions,
        "cone": cone,
        "events": events,
        "profile": profile,
        "latest": _public(latest),
        "labels": BUILDUP_LABEL,
    }

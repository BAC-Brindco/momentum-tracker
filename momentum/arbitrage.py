"""Cash-and-carry and calendar-spread monitor over every NSE future. Live, from Kite.

WHAT THIS IS
------------
A scanner for the two basis trades an arbitrage desk runs on NSE F&O:

  CASH & CARRY     buy the stock, sell its future, hold to expiry. The future
                   converges to spot, so the locked-in return is the basis
                   F/S - 1. Annualised and net of costs, compare it with a hurdle
                   rate (the desk's cost of money) to tell whether the carry pays.
  REVERSE C&C      sell stock you already hold, buy the future. This is the opportunity
                   when the future trades at a DISCOUNT, which you capture by
                   holding the future instead of the stock.
  CALENDAR         sell the far future and buy the near one (or the reverse). The
                   spread F2/F1 - 1 over (d2 - d1) days is the market's implied
                   FORWARD carry rate between the two expiries. A forward rate far
                   from the near-month carry is a kink in the term structure.

Every number comes in two prices:
  * last-traded  F/S on last prices. Works after the close, but neither leg is
                 a price you can trade at
  * executable   F_bid / S_ask (or the reverse): what crossing both spreads gets
                 you right now. None when either side's book is empty (after
                 hours, or an illiquid contract). Opportunities rank on this.

WHAT THIS IS NOT
----------------
Not a backtest and not a recommendation. Strategy_13 (D:\\02_Research\\
Strategy_13_CashCarry) found the EOD futures basis averages roughly the call rate and
closing-basis dislocations revert within a day, so a stale row is noise. What the
screen does is put the live, executable spread next to its costs. Dividends are
NOT modelled: an ex-date before expiry makes the basis look thin, but a carry
holder of the stock receives the dividend, so the C&C figures here understate it.
For a reverse-C&C short seller the dividend is a cost they owe.

COSTS (fractions of notional, per leg, retail-statutory as of 2026-04)
  delivery STT 0.10% on spot buy AND sell, futures STT 0.05% on the futures sell
  (raised from 0.02% on 2026-04-01), stamp 0.015% on delivery buy and 0.002% on futures
  buy, plus exchange and SEBI fees with GST at about 0.005%. Brokerage is excluded.
  A C&C held to expiry costs about 0.27% round trip, which is why a 30-day carry needs
  about 3.3% annualised just to break even. Callers can override the total.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
import threading
import time

import structlog

from app.config import Settings, get_settings
from momentum import live, macro

log = structlog.get_logger(__name__)

IST = live.IST
QUOTE_BATCH = 500        # Kite's /quote maximum per request
QUOTE_PAUSE = 1.1        # Kite rate-limits /quote to about one request a second
CACHE_SECONDS = 10       # one fetch serves every viewer for this long
MAX_EXPIRIES = 3         # NSE lists near / next / far monthly futures

# Index futures whose underlying spot is an NSE index, not a stock ticker.
INDEX_SPOT = {
    "NIFTY": "NIFTY 50",
    "BANKNIFTY": "NIFTY BANK",
    "FINNIFTY": "NIFTY FIN SERVICE",
    "MIDCPNIFTY": "NIFTY MID SELECT",
    "NIFTYNXT50": "NIFTY NEXT 50",
}

# Cost model. Fractions of notional. See the module docstring.
COSTS_CC = {
    "spot_buy_stt": 0.0010,
    "spot_sell_stt": 0.0010,
    "fut_sell_stt": 0.0005,
    "stamp_delivery_buy": 0.00015,
    "exchange_sebi_gst": 0.00005,
}
COSTS_CAL = {
    "fut_sell_stt_entry": 0.0005,      # the leg sold to open
    "fut_sell_stt_exit": 0.0005,       # the long leg sold to close
    "stamp_fut_buy": 0.00002,
    "exchange_sebi_gst": 0.00005,
}
DEFAULT_HURDLE = 0.065                 # annual; roughly a liquid fund / T-bill
DEFAULT_COST_CC = sum(COSTS_CC.values())
DEFAULT_COST_CAL = sum(COSTS_CAL.values())

_lock = threading.Lock()
_cache: dict = {"t": None, "val": None}


# ------------------------------------------------------------------ universe
def universe(nfo_rows: list[dict], today: dt.date) -> dict[str, list[dict]]:
    """name -> its live futures, nearest expiry first (at most MAX_EXPIRIES).

    Kite's NFO dump lists every future of every underlying. Expired contracts are
    dropped. A contract expiring TODAY is kept, because the expiry-day roll is the
    richest moment in the cycle (Strategy_13)."""
    out: dict[str, list[dict]] = {}
    for r in nfo_rows:
        if r.get("instrument_type") != "FUT" or r.get("segment") not in ("NFO-FUT", None):
            continue
        try:
            exp = dt.date.fromisoformat(r["expiry"])
        except (KeyError, ValueError):
            continue
        if exp < today:
            continue
        out.setdefault(r["name"], []).append({
            "tradingsymbol": r["tradingsymbol"],
            "expiry": exp,
            "lot": int(float(r.get("lot_size") or 0)) or None,
        })
    for name in out:
        out[name] = sorted(out[name], key=lambda x: x["expiry"])[:MAX_EXPIRIES]
    return out


def spot_key(name: str) -> str:
    return f"NSE:{INDEX_SPOT.get(name, name)}"


# ------------------------------------------------------------------- quotes
def _fetch(keys: list[str], s: Settings) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in range(0, len(keys), QUOTE_BATCH):
        if i:
            time.sleep(QUOTE_PAUSE)
        chunk = keys[i:i + QUOTE_BATCH]
        out.update(live._call("/quote", s, params=[("i", k) for k in chunk]))
    return out


def _book(q: dict | None) -> dict:
    """Last price, best bid/ask and the bits of a Kite quote the screen needs."""
    if not q:
        return {"ltp": None, "bid": None, "ask": None, "oi": None, "volume": None}
    depth = q.get("depth") or {}
    buy = (depth.get("buy") or [{}])[0]
    sell = (depth.get("sell") or [{}])[0]
    bid = buy.get("price") or None
    ask = sell.get("price") or None
    # A zero-quantity level is Kite's "empty book" placeholder, not a quote.
    if not buy.get("quantity"):
        bid = None
    if not sell.get("quantity"):
        ask = None
    return {
        "ltp": q.get("last_price") or None,
        "bid": bid,
        "ask": ask,
        "oi": q.get("oi"),
        "volume": q.get("volume"),
        "close": (q.get("ohlc") or {}).get("close") or None,
    }


def _spread_bp(b: dict) -> float | None:
    if b["bid"] and b["ask"] and b["ask"] >= b["bid"]:
        mid = (b["bid"] + b["ask"]) / 2
        return round(1e4 * (b["ask"] - b["bid"]) / mid, 1)
    return None


def _ann(frac: float | None, days: int) -> float | None:
    if frac is None:
        return None
    return frac * 365.0 / max(days, 1)


def _r(v: float | None, d: int = 6) -> float | None:
    return None if v is None or not math.isfinite(v) else round(v, d)


# ----------------------------------------------------------------- compute
def build(fut_map: dict[str, list[dict]], quotes: dict[str, dict], today: dt.date) -> dict:
    """Raw legs per underlying, before any cost or hurdle is applied. Pure: tested
    without Kite."""
    rows: list[dict] = []
    for name, futs in sorted(fut_map.items()):
        sb = _book(quotes.get(spot_key(name)))
        legs = []
        for f in futs:
            fb = _book(quotes.get(f"NFO:{f['tradingsymbol']}"))
            days = (f["expiry"] - today).days
            lot = f["lot"]
            legs.append({
                "tradingsymbol": f["tradingsymbol"],
                "expiry": f["expiry"].isoformat(),
                "days": days,
                "lot": lot,
                "ltp": fb["ltp"], "bid": fb["bid"], "ask": fb["ask"],
                "oi_contracts": (round(fb["oi"] / lot) if fb["oi"] and lot else None),
                "volume_contracts": (round(fb["volume"] / lot) if fb["volume"] and lot else None),
                "contract_value": (round(fb["ltp"] * lot) if fb["ltp"] and lot else None),
                "spread_bp": _spread_bp(fb),
            })
        rows.append({
            "name": name,
            "kind": "index" if name in INDEX_SPOT else "stock",
            "spot": {"ltp": sb["ltp"], "bid": sb["bid"], "ask": sb["ask"],
                     "spread_bp": _spread_bp(sb)},
            "legs": legs,
        })
    return {"rows": rows}


def carry(row: dict, leg: dict, cost: float, hurdle: float) -> dict | None:
    """One cash-and-carry line: spot vs one future."""
    s, f = row["spot"], leg
    if not (s["ltp"] and f["ltp"]):
        return None
    days = leg["days"]
    basis = f["ltp"] / s["ltp"] - 1
    # Executable both ways: long carry crosses spot ask + future bid; reverse crosses
    # spot bid + future ask.
    ex_long = (f["bid"] / s["ask"] - 1) if (f["bid"] and s["ask"]) else None
    ex_rev = (f["ask"] / s["bid"] - 1) if (f["ask"] and s["bid"]) else None
    ref_long = ex_long if ex_long is not None else basis
    ref_rev = ex_rev if ex_rev is not None else basis
    net_long = _ann(ref_long - cost, days)
    # Reverse: you give up the stock's carry and earn the hurdle on the cash you free
    # up. The trade pays when the discount is deeper than the cost.
    net_rev = _ann(-ref_rev - cost, days)
    return {
        "name": row["name"], "kind": row["kind"],
        "tradingsymbol": leg["tradingsymbol"], "expiry": leg["expiry"], "days": days,
        "spot": s["ltp"], "fut": f["ltp"],
        "basis_pts": _r(f["ltp"] - s["ltp"], 2),
        "basis_pct": _r(basis),
        "basis_ann": _r(_ann(basis, days)),
        "exec_long_pct": _r(ex_long),
        "exec_long_ann": _r(_ann(ex_long, days)),
        "exec_rev_pct": _r(ex_rev),
        "net_long_ann": _r(net_long),
        "edge_long": _r(net_long - hurdle) if net_long is not None else None,
        "net_rev_ann": _r(net_rev),
        "edge_rev": _r(net_rev + hurdle) if net_rev is not None else None,
        "executable": ex_long is not None,
        "lot": leg["lot"], "contract_value": leg["contract_value"],
        "oi_contracts": leg["oi_contracts"], "volume_contracts": leg["volume_contracts"],
        "fut_spread_bp": leg["spread_bp"], "spot_spread_bp": s["spread_bp"],
        "expiry_today": days == 0,
    }


def calendar(row: dict, near: dict, far: dict, cost: float, hurdle: float) -> dict | None:
    """One calendar line: two futures of the same underlying."""
    if not (near["ltp"] and far["ltp"]):
        return None
    gap = far["days"] - near["days"]
    if gap <= 0:
        return None
    spread = far["ltp"] / near["ltp"] - 1
    fwd = _ann(spread, gap)
    # Short calendar (sell far, buy near): earns the spread, so it pays when the far
    # leg is RICH. Long calendar: pays when it is CHEAP.
    ex_short = (far["bid"] / near["ask"] - 1) if (far["bid"] and near["ask"]) else None
    ex_long = (far["ask"] / near["bid"] - 1) if (far["ask"] and near["bid"]) else None
    s = row["spot"]["ltp"]
    near_carry = _ann(near["ltp"] / s - 1, near["days"]) if s else None
    ref_short = ex_short if ex_short is not None else spread
    ref_long = ex_long if ex_long is not None else spread
    net_short = _ann(ref_short - cost, gap)        # forward carry you lock in
    net_long = _ann(-ref_long - cost, gap)         # what buying a cheap far pays
    return {
        "name": row["name"], "kind": row["kind"],
        "near": near["tradingsymbol"], "far": far["tradingsymbol"],
        "near_expiry": near["expiry"], "far_expiry": far["expiry"],
        "near_days": near["days"], "gap_days": gap,
        "near_px": near["ltp"], "far_px": far["ltp"],
        "spread_pts": _r(far["ltp"] - near["ltp"], 2),
        "spread_pct": _r(spread),
        "fwd_ann": _r(fwd),
        "near_carry_ann": _r(near_carry),
        "kink": _r(fwd - near_carry) if (fwd is not None and near_carry is not None) else None,
        "exec_short_pct": _r(ex_short),
        "exec_long_pct": _r(ex_long),
        "net_short_ann": _r(net_short),
        "edge_short": _r(net_short - hurdle) if net_short is not None else None,
        "net_long_ann": _r(net_long),
        "edge_long": _r(net_long + hurdle) if net_long is not None else None,
        "executable": ex_short is not None,
        "lot": far["lot"],
        "far_oi_contracts": far["oi_contracts"],
        "far_volume_contracts": far["volume_contracts"],
        "far_spread_bp": far["spread_bp"], "near_spread_bp": near["spread_bp"],
    }


def evaluate(raw: dict, hurdle: float = DEFAULT_HURDLE, cost_cc: float = DEFAULT_COST_CC,
             cost_cal: float = DEFAULT_COST_CAL) -> dict:
    """Cost- and hurdle-adjusted carry and calendar tables from the raw legs."""
    carries: list[dict] = []
    cals: list[dict] = []
    indices: list[dict] = []
    for row in raw["rows"]:
        lines = [c for c in (carry(row, leg, cost_cc, hurdle) for leg in row["legs"]) if c]
        carries.extend(lines)
        legs = row["legs"]
        for a, b in zip(legs, legs[1:]):
            c = calendar(row, a, b, cost_cal, hurdle)
            if c:
                cals.append(c)
        if row["kind"] == "index":
            indices.append({"name": row["name"], "spot": row["spot"]["ltp"],
                            "curve": [{"expiry": c["expiry"], "days": c["days"],
                                       "fut": c["fut"], "basis_pts": c["basis_pts"],
                                       "basis_ann": c["basis_ann"]} for c in lines]})

    # Relative value: each stock's near-month carry against the cross-section. The
    # median is the market's going carry rate. A name far above it is rich, and one far
    # below is cheap, regardless of where the absolute hurdle sits.
    near_stock = [c for c in carries if c["kind"] == "stock"]
    near_by_name: dict[str, dict] = {}
    for c in near_stock:
        if c["name"] not in near_by_name and c["days"] > 0:
            near_by_name[c["name"]] = c
    anns = [c["basis_ann"] for c in near_by_name.values() if c["basis_ann"] is not None]
    med = statistics.median(anns) if anns else None
    mad = statistics.median([abs(a - med) for a in anns]) if anns else None
    for c in carries:
        if med is not None and mad and c["basis_ann"] is not None:
            c["rv_z"] = _r((c["basis_ann"] - med) / (1.4826 * mad), 2)
        else:
            c["rv_z"] = None

    def cnt(xs, k):
        return sum(1 for x in xs if x.get(k) is not None and x[k] > 0)

    return {
        "carry": carries,
        "calendar": cals,
        "indices": indices,
        "summary": {
            "underlyings": len(raw["rows"]),
            "futures": sum(len(r["legs"]) for r in raw["rows"]),
            "median_stock_carry_ann": _r(med),
            "carry_above_hurdle": cnt(carries, "edge_long"),
            "reverse_opportunities": cnt(carries, "edge_rev"),
            "calendar_rich": cnt(cals, "edge_short"),
            "calendar_cheap": cnt(cals, "edge_long"),
            "executable_share": _r(
                sum(1 for c in carries if c["executable"]) / len(carries), 3
            ) if carries else None,
        },
    }


# ------------------------------------------------------------------- entry
def raw_snapshot(s: Settings | None = None) -> dict:
    """Fetch (or reuse, for CACHE_SECONDS) the live legs for every NSE future."""
    s = s or get_settings()
    with _lock:
        if _cache["t"] is not None and time.monotonic() - _cache["t"] < CACHE_SECONDS:
            return _cache["val"]
        today = dt.datetime.now(IST).date()
        fut_map = universe(macro._dump("NFO", s), today)
        keys = sorted({spot_key(n) for n in fut_map}
                      | {f"NFO:{f['tradingsymbol']}" for fs in fut_map.values() for f in fs})
        t0 = time.monotonic()
        quotes = _fetch(keys, s)
        raw = build(fut_map, quotes, today)
        raw.update(
            as_of=dt.datetime.now(IST).isoformat(timespec="seconds"),
            market=live.market_state(),
            quoted=len(quotes), requested=len(keys),
            fetch_ms=round(1000 * (time.monotonic() - t0)),
        )
        log.info("arb_snapshot", underlyings=len(fut_map), keys=len(keys),
                 quoted=len(quotes), ms=raw["fetch_ms"])
        _cache.update(t=time.monotonic(), val=raw)
        return raw


def snapshot(hurdle: float = DEFAULT_HURDLE, cost_cc: float = DEFAULT_COST_CC,
             cost_cal: float = DEFAULT_COST_CAL, s: Settings | None = None) -> dict:
    raw = raw_snapshot(s)
    out = evaluate(raw, hurdle, cost_cc, cost_cal)
    out.update(
        as_of=raw["as_of"], market=raw["market"], quoted=raw["quoted"],
        requested=raw["requested"], fetch_ms=raw["fetch_ms"],
        params={"hurdle": hurdle, "cost_cc": cost_cc, "cost_cal": cost_cal},
        defaults={"hurdle": DEFAULT_HURDLE, "cost_cc": round(DEFAULT_COST_CC, 6),
                  "cost_cal": round(DEFAULT_COST_CAL, 6),
                  "cost_cc_breakdown": COSTS_CC, "cost_cal_breakdown": COSTS_CAL},
    )
    return out

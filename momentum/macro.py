"""Cross-market board: NIFTY 50, SENSEX, USD/INR, gold, S&P 500, Brent.

Everything is Kite except Brent and the S&P 500, which come from
momentum/global_feed.py (CNBC + Yahoo, cross-checked).

KITE IS AN INDIAN BROKER
------------------------
Kite carries NSE, BSE, NSE currency (CDS) and MCX. That settles what each tile can
honestly be (checked against the instrument dumps on 2026-10-05):

    NIFTY 50   NSE:NIFTY 50                 the index itself
    SENSEX     BSE:SENSEX                   the index itself
    USD/INR    CDS USDINR monthly future    there is no spot rate on Kite; the
                                            near-month future sits a few paise of
                                            forward premium above spot
    Gold       MCX GOLD (1 kg) future       Rs per 10 g. The $/troy oz figure is
                                            derived with live USD/INR, and MCX prices
                                            carry India's import duty, so it reads
                                            ~6-9% ABOVE COMEX. Labelled as such.
    S&P 500    NOT KITE: the index via      Kite's only S&P instrument is Mirae's
               global_feed, + E-mini line   Top 50 ETF, which ran ~5%/day on its own
                                            premium on 2026-10-05/06; dropped 10-06
    Brent      NOT KITE: ICE Brent via      MCX lists no Brent, and its CRUDEOIL is
               global_feed (CNBC + Yahoo)   WTI -- ~$11 below Brent on 2026-10-06, so
                                            the MCX proxy was dropped that day

A proxy would carry `proxy: true`; none is left. Every tile prints a note on what it
is and where it came from, so a tile never claims to be something it is not.

FUTURES ROLL BY CALENDAR, NOT BY VOLUME
---------------------------------------
Each future uses the nearest contract expiring at least `roll_days` from today. Volume
would be the truer liquidity signal, but at 09:01 every contract has traded nothing,
and a tile that flips contract mid-morning shows a fake jump. The day counts are set
where the front month's liquidity actually moves: MCX gold enters its tender period
about a week before expiry (on 2026-10-05 the expiring OCT contract had traded 7 lots
against DEC's 1,550).

Display only, like momentum/live.py. Nothing the scan computes reads this.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
import threading
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

import structlog

from app.config import Settings, get_settings
from momentum import global_feed, live

log = structlog.get_logger(__name__)

IST = live.IST
TROY_OZ_G = 31.1034768

# key, label, exchange, how to pick the instrument, unit, proxy note
BOARD: list[dict] = [
    {"key": "nifty", "label": "NIFTY 50", "exchange": "NSE", "symbol": "NIFTY 50",
     "unit": "pts", "session": "NSE"},
    {"key": "sensex", "label": "SENSEX", "exchange": "BSE", "symbol": "SENSEX",
     "unit": "pts", "session": "NSE"},
    {"key": "usdinr", "label": "USD / INR", "exchange": "CDS", "root": "USDINR",
     "monthly": True, "roll_days": 2, "unit": "₹", "session": "CDS",
     "note": "Near-month NSE future, not spot"},
    {"key": "gold", "label": "Gold", "exchange": "MCX", "root": "GOLD", "roll_days": 8,
     "unit": "₹/10g", "session": "MCX",
     "usd": {"factor": TROY_OZ_G / 10, "unit": "/troy oz", "headline": False, "decimals": 2},
     "note": "MCX future; $/oz is derived via USD/INR and includes Indian import duty"},
    {"key": "spx", "label": "S&P 500", "external": "spx", "alt": "es", "unit": "pts",
     "what": "S&P 500 index",
     "closed_note": "US cash market shut -- last close shown; the E-mini line is live"},
    {"key": "brent", "label": "Brent crude", "external": "brent", "unit": "/bbl",
     "what": "ICE Brent"},
]

_inst_lock = threading.Lock()
_inst: dict[str, tuple[dt.date, list[dict]]] = {}
_snap_lock = threading.Lock()
_snap: dict = {"t": float("-inf"), "val": None}
_spark_lock = threading.Lock()
_spark: dict = {"t": float("-inf"), "val": None}


# --------------------------------------------------------------- instruments
def _dump(exchange: str, s: Settings) -> list[dict]:
    """Kite's instrument CSV for one exchange, cached for the IST day (Kite rebuilds
    it once a morning)."""
    today = dt.datetime.now(IST).date()
    with _inst_lock:
        hit = _inst.get(exchange)
        if hit and hit[0] == today:
            return hit[1]
    key, tok, _src = live.credentials(s)
    if not (key and tok):
        raise live.KiteError("no valid Kite access token for today -- the Kite login has not run")
    req = urllib.request.Request(
        f"{live.API}/instruments/{exchange}",
        headers={"X-Kite-Version": "3", "Authorization": f"token {key}:{tok}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            rows = list(csv.DictReader(io.StringIO(resp.read().decode())))
    except urllib.error.HTTPError as e:
        raise live.KiteError(f"Kite {e.code} on instruments/{exchange}") from e
    with _inst_lock:
        _inst[exchange] = (today, rows)
    return rows


def pick_future(rows: list[dict], root: str, today: dt.date, roll_days: int,
                monthly: bool = False) -> dict | None:
    """The nearest `root` future expiring at least `roll_days` after `today`.
    `monthly` drops the weekly USDINR series (USDINR26O09FUT), which are thin."""
    pat = re.compile(rf"^{re.escape(root)}\d\d[A-Z]{{3}}FUT$")
    best = None
    for r in rows:
        if r["name"] != root or r["instrument_type"] != "FUT":
            continue
        if monthly and not pat.match(r["tradingsymbol"]):
            continue
        exp = dt.date.fromisoformat(r["expiry"])
        if (exp - today).days < roll_days:
            continue
        if best is None or exp < best[0]:
            best = (exp, r)
    return best[1] if best else None


def resolve(s: Settings | None = None) -> dict[str, dict]:
    """key -> {exchange, tradingsymbol, instrument_token, expiry}."""
    s = s or get_settings()
    today = dt.datetime.now(IST).date()
    out: dict[str, dict] = {}
    for b in BOARD:
        if b.get("external"):
            continue
        if "symbol" in b:
            out[b["key"]] = {"exchange": b["exchange"], "tradingsymbol": b["symbol"],
                             "instrument_token": None, "expiry": None}
            continue
        r = pick_future(_dump(b["exchange"], s), b["root"], today, b["roll_days"],
                        b.get("monthly", False))
        if r is None:
            log.warning("macro_no_contract", key=b["key"], root=b["root"])
            continue
        out[b["key"]] = {"exchange": b["exchange"], "tradingsymbol": r["tradingsymbol"],
                         "instrument_token": int(r["instrument_token"]),
                         "expiry": r["expiry"]}
    return out


# ------------------------------------------------------------------ sessions
def _us_dst(now: dt.datetime) -> bool:
    return bool(now.astimezone(ZoneInfo("America/New_York")).dst())


def session_state(session: str, now: dt.datetime | None = None) -> str:
    """'open' / 'closed' per venue. MCX's evening session tracks US hours: 23:55 while
    the US is on daylight time, 23:30 otherwise. Exchange holidays are not known here;
    on one the quote simply stops moving."""
    now = (now or dt.datetime.now(IST)).astimezone(IST)
    if now.weekday() >= 5:
        return "closed"
    t = now.time()
    if session == "NSE":
        return "open" if dt.time(9, 15) <= t <= dt.time(15, 30) else "closed"
    if session == "CDS":
        return "open" if dt.time(9, 0) <= t <= dt.time(17, 0) else "closed"
    if session == "MCX":
        end = dt.time(23, 55) if _us_dst(now) else dt.time(23, 30)
        return "open" if dt.time(9, 0) <= t <= end else "closed"
    return "closed"


# --------------------------------------------------------------------- quotes
def _row(b: dict, inst: dict | None, q: dict | None, now: dt.datetime) -> dict:
    ohlc = (q or {}).get("ohlc") or {}
    ltp = (q or {}).get("last_price")
    prev = ohlc.get("close")
    ok = ltp is not None and prev
    return {
        "key": b["key"],
        "label": b["label"],
        "unit": b["unit"],
        "currency": b.get("currency", "INR"),
        "source": "kite",
        "proxy": bool(b.get("proxy")),
        "note": b.get("note"),
        "instrument": f"{inst['exchange']}:{inst['tradingsymbol']}" if inst else None,
        "expiry": inst["expiry"] if inst else None,
        "session": session_state(b["session"], now),
        "ltp": ltp,
        "open": ohlc.get("open"),
        "high": ohlc.get("high"),
        "low": ohlc.get("low"),
        "prev_close": prev,
        "change": round(ltp - prev, 4) if ok else None,
        "change_pct": round(100 * (ltp - prev) / prev, 2) if ok else None,
        "volume": (q or {}).get("volume"),
        "last_trade_time": (q or {}).get("last_trade_time"),
    }


def to_usd(inr: float | None, usdinr: float | None, factor: float = 1.0,
           digits: int = 2) -> float | None:
    """An INR price in USD at the live USD/INR, times a unit factor."""
    if not inr or not usdinr:
        return None
    return round(inr * factor / usdinr, digits)


def gold_usd_oz(gold_inr_10g: float | None, usdinr: float | None) -> float | None:
    """Rs per 10 g -> US$ per troy ounce."""
    return to_usd(gold_inr_10g, usdinr, TROY_OZ_G / 10)


_SRC = {"cnbc": "CNBC", "yahoo": "Yahoo"}


def _global_row(b: dict, q: dict, alt: dict | None) -> dict:
    """A tile fed by global_feed: the quote, the cross-check, and for the S&P the
    E-mini future as a second line (it trades ~23h; the cash index ~6.5h)."""
    base = {
        "key": b["key"], "label": b["label"], "unit": b["unit"], "currency": "USD",
        "proxy": False, "open": None, "volume": None,
    }
    if "error" in q:
        return {**base, "source": None, "instrument": None, "expiry": None,
                "session": global_feed.session_state(b["external"]), "ltp": None,
                "high": None, "low": None, "prev_close": None, "change": None,
                "change_pct": None, "last_trade_time": None, "error": q["error"],
                "note": None}
    chk = q.get("check")
    note = f"{b['what']} via {_SRC[q['source']]}"
    if chk:
        note += f"; {_SRC[chk['source']]} {chk['ltp']:,.2f} ({chk['gap_pct']:.2f}% apart)"
    else:
        note += "; cross-check source down"
    if q.get("stale"):
        note += "; STALE -- both feeds failed, last good quote shown"
    if q["session"] == "closed" and b.get("closed_note"):
        note += "; " + b["closed_note"]
    row = {
        **base,
        "source": q["source"],
        "instrument": q.get("contract_name") or q.get("contract"),
        "expiry": q.get("expiry"),
        "session": q["session"],
        "ltp": q["ltp"], "open": q.get("open"), "high": q.get("high"), "low": q.get("low"),
        "prev_close": q.get("prev_close"),
        "change": q.get("change"), "change_pct": q.get("change_pct"),
        "volume": q.get("volume"),
        "last_trade_time": q["last_trade"].replace("T", " ")[:19],
        "error": None,
        "stale": q.get("stale", False),
        "disagree": bool(chk and chk["disagree"]),
        "note": note,
    }
    if alt is not None and "error" not in alt:
        row["alt"] = {
            "label": alt.get("contract_name") or "E-mini",
            "ltp": alt["ltp"], "change": alt.get("change"), "change_pct": alt.get("change_pct"),
            "session": alt["session"], "stale": alt.get("stale", False),
            "disagree": bool(alt.get("check") and alt["check"]["disagree"]),
        }
    return row


def snapshot(s: Settings | None = None) -> dict:
    """One /quote call for the whole board. Shared across viewers for 2s, since Kite
    allows about one quote request a second."""
    s = s or get_settings()
    with _snap_lock:
        if time.monotonic() - _snap["t"] < 2.0 and _snap["val"] is not None:
            return _snap["val"]
    # Kite and the Brent feed fail independently, and neither takes the other down:
    # a dead token blanks the Kite tiles with the reason, not the whole page.
    kite_err = None
    try:
        insts = resolve(s)
        ids = [f"{v['exchange']}:{v['tradingsymbol']}" for v in insts.values()]
        data = live._call("/quote", s, params=[("i", x) for x in ids]) if ids else {}
    except live.KiteError as exc:
        insts, data, kite_err = {}, {}, str(exc)
    now = dt.datetime.now(IST)
    ext = [b["external"] for b in BOARD if b.get("external")]
    ext += [b["alt"] for b in BOARD if b.get("alt")]
    try:
        g = global_feed.quotes(ext)
    except Exception as exc:  # noqa: BLE001 -- quotes() reports per key; belt and braces
        g = {k: {"error": str(exc)} for k in ext}
    rows = []
    for b in BOARD:
        if b.get("external"):
            rows.append(_global_row(b, g[b["external"]], g.get(b.get("alt"))))
            continue
        inst = insts.get(b["key"])
        q = data.get(f"{inst['exchange']}:{inst['tradingsymbol']}") if inst else None
        r = _row(b, inst, q, now)
        r["error"] = kite_err
        rows.append(r)
    if kite_err and all(r["ltp"] is None for r in rows):
        raise live.KiteError(kite_err)
    # USD views: today's price at today's USD/INR against yesterday's close at
    # yesterday's, so the % move is the move a dollar holder saw.
    fx = next(r for r in rows if r["key"] == "usdinr")
    for b, r in zip(BOARD, rows):
        u = b.get("usd")
        if not u:
            continue
        d = u["decimals"]
        now_ = to_usd(r["ltp"], fx["ltp"], u["factor"], d)
        prev_ = to_usd(r["prev_close"], fx["prev_close"], u["factor"], d)
        r["usd"] = {
            "unit": u["unit"],
            "headline": u["headline"],
            "decimals": d,
            "ltp": now_,
            "prev_close": prev_,
            "high": to_usd(r["high"], fx["ltp"], u["factor"], d),
            "low": to_usd(r["low"], fx["ltp"], u["factor"], d),
            "change": round(now_ - prev_, d) if now_ and prev_ else None,
            "change_pct": round(100 * (now_ - prev_) / prev_, 2) if now_ and prev_ else None,
        }
    val = {
        "as_of": now.isoformat(timespec="seconds"),
        "kite_error": kite_err,
        "any_open": any(r["session"] == "open" for r in rows),
        "board": rows,
    }
    with _snap_lock:
        _snap.update(t=time.monotonic(), val=val)
    return val


# ------------------------------------------------------------------ intraday
def _token_for(inst: dict, s: Settings) -> int | None:
    if inst["instrument_token"]:
        return inst["instrument_token"]
    for r in _dump(inst["exchange"], s):
        if r["tradingsymbol"] == inst["tradingsymbol"] and r["segment"] in (
            inst["exchange"], "INDICES"
        ):
            return int(r["instrument_token"])
    return None


def intraday(s: Settings | None = None) -> dict:
    """5-minute closes for each tile's latest session (today, or the last trading day
    when today has not opened). Cached 60s: six historical calls a minute is well
    inside Kite's three a second."""
    s = s or get_settings()
    with _spark_lock:
        if time.monotonic() - _spark["t"] < 60 and _spark["val"] is not None:
            return _spark["val"]
    try:
        insts = resolve(s)
    except live.KiteError as exc:
        log.warning("macro_intraday_kite_down", error=str(exc))
        insts = {}
    now = dt.datetime.now(IST)
    frm = (now - dt.timedelta(days=6)).strftime("%Y-%m-%d 00:00:00")
    to = now.strftime("%Y-%m-%d %H:%M:%S")
    series: dict[str, dict] = {}
    for b in BOARD:
        inst = insts.get(b["key"])
        tok = _token_for(inst, s) if inst else None
        if not tok:
            continue
        try:
            c = live._call(f"/instruments/historical/{tok}/5minute", s,
                           params=[("from", frm), ("to", to)])["candles"]
        except live.KiteError as exc:
            log.warning("macro_intraday_failed", key=b["key"], error=str(exc))
            continue
        if not c:
            continue
        day = c[-1][0][:10]
        bars = [x for x in c if x[0][:10] == day]
        series[b["key"]] = {
            "date": day,
            "t": [x[0][11:16] for x in bars],
            "close": [x[4] for x in bars],
        }
        time.sleep(0.35)
    # USD-headline tiles get their line in USD too: each bar at the USD/INR bar of the
    # same minute, else the latest one before it (CDS shuts at 17:00, MCX runs on).
    for bd in BOARD:
        if bd.get("external"):
            ser = global_feed.intraday(bd["external"])
            if ser:
                series[bd["key"]] = ser
    fx = series.get("usdinr")
    for bd in BOARD:
        u, ser = bd.get("usd"), series.get(bd["key"])
        if not (u and u["headline"] and ser and fx and fx["date"] == ser["date"]):
            continue
        rate = dict(zip(fx["t"], fx["close"]))
        last, out = None, []
        for t, c in zip(ser["t"], ser["close"]):
            last = rate.get(t, last) or (min(rate.items())[1] if rate else None)
            out.append(to_usd(c, last, u["factor"], u["decimals"]))
        ser["close_usd"] = out
    val = {"as_of": now.isoformat(timespec="seconds"), "series": series}
    with _spark_lock:
        _spark.update(t=time.monotonic(), val=val)
    return val

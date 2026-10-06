"""Global prices from outside Kite: ICE Brent, the S&P 500 and its E-mini future.

WHY THIS EXISTS
---------------
Kite carries Indian venues only. Its stand-ins were wrong by too much to show:
  * Brent: MCX CRUDEOIL settles on NYMEX WTI, ~$11 below Brent on 2026-10-06.
  * S&P 500: the only Kite instrument is Mirae's S&P 500 Top 50 ETF, which rose ~5% a
    day on 2026-10-05/06 on its own premium to NAV while the index moved <1%.
So these come from two free, keyless feeds instead.

TWO SOURCES PER INSTRUMENT, CROSS-CHECKED
-----------------------------------------
    key     CNBC (primary)   Yahoo (fallback)  what it is
    brent   @LCO.1           BZ=F              ICE Brent front month (Yahoo's NYMEX
                                               Brent cash-settles on ICE Brent)
    spx     .SPX             ^GSPC             S&P 500 cash index
    es      @SP.1            ES=F              CME E-mini S&P 500 front month

Both are unofficial endpoints with no contract, which is exactly why there are two.
Each refresh asks every source in parallel (~0.3s), then per instrument:
  * serves CNBC unless it failed, or -- while the market is open -- its last trade is
    >20 min older than Yahoo's (a frozen feed);
  * reports the other source's price and flags `disagree` beyond 0.75%: one of them
    has rolled contract or frozen, and the tile says so instead of picking silently;
  * if both fail, serves the last good quote for up to 30 minutes, marked stale;
    after that the tile shows the error. A number that has quietly stopped is worse
    than no number.

THE CHANGE COMES FROM THE FEED'S OWN `change`, NOT ITS PREVIOUS CLOSE
---------------------------------------------------------------------
After the US close CNBC rolls .SPX's previous_day_closing to that day's close, so
last - previous_close reads 0.00% all night. Its `change` field still carries the
session's move, so prev = last - change, with previous_day_closing only as a fallback.
CNBC also gives a closed index's last_time as a bare date; it is read as that day's
16:00 New York close.

Front-month rolls happen on the feeds' own schedule; the contract is shown on the tile.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import structlog

log = structlog.get_logger(__name__)

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/129.0 Safari/537.36")
DISAGREE_PCT = 0.75
STALE_GAP_S = 20 * 60
LAST_GOOD_MAX_S = 30 * 60
QUOTE_TTL_S = 15
BARS_TTL_S = 60


def _ice_brent(t: dt.datetime) -> bool:
    """ICE Brent: 01:00-23:00 London Mon-Fri, opening 23:00 Sunday."""
    lon = t.astimezone(LONDON)
    wd, hm = lon.weekday(), lon.time()
    if wd == 6:
        return hm >= dt.time(23, 0)
    return wd < 5 and dt.time(1, 0) <= hm < dt.time(23, 0)


def _nyse(t: dt.datetime) -> bool:
    ny = t.astimezone(NEW_YORK)
    return ny.weekday() < 5 and dt.time(9, 30) <= ny.time() < dt.time(16, 0)


def _cme_equity(t: dt.datetime) -> bool:
    """CME Globex equity futures: Sun 18:00 - Fri 17:00 New York, 17:00-18:00 break."""
    ny = t.astimezone(NEW_YORK)
    wd, hm = ny.weekday(), ny.time()
    if wd == 5:
        return False
    if wd == 6:
        return hm >= dt.time(18, 0)
    if wd == 4 and hm >= dt.time(17, 0):
        return False
    return not (dt.time(17, 0) <= hm < dt.time(18, 0))


# Holidays are not known; on one the quote stops moving and its last-trade time shows it.
SPECS: dict[str, dict] = {
    "brent": {"cnbc": "@LCO.1", "yahoo": "BZ=F", "open": _ice_brent,
              "tz": LONDON, "session": (dt.time(1, 0), dt.time(23, 0))},
    "spx": {"cnbc": ".SPX", "yahoo": "^GSPC", "open": _nyse,
            "tz": NEW_YORK, "session": (dt.time(9, 30), dt.time(16, 0))},
    "es": {"cnbc": "@SP.1", "yahoo": "ES=F", "open": _cme_equity,
           "tz": NEW_YORK, "session": None},
}

_lock = threading.Lock()
_q: dict[str, dict] = {}    # key -> {t, val, good, good_t}
_b: dict[str, dict] = {}    # key -> {t, val}


class FeedError(RuntimeError):
    pass


def session_state(key: str, now: dt.datetime | None = None) -> str:
    return "open" if SPECS[key]["open"](now or dt.datetime.now(dt.UTC)) else "closed"


def _get_json(url: str, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise FeedError(f"HTTP {e.code}") from e
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise FeedError(str(e)[:120]) from e


def _f(v) -> float | None:
    try:
        return float(str(v).replace(",", "").replace("%", "").replace("+", ""))
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------- sources
def _cnbc_time(s: str) -> dt.datetime:
    if "T" not in s:  # a closed index: bare date -> that day's New York close
        d = dt.date.fromisoformat(s[:10])
        return dt.datetime.combine(d, dt.time(16, 0), NEW_YORK)
    return dt.datetime.fromisoformat(s)


def cnbc_quote(symbol: str) -> dict:
    url = ("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?"
           f"symbols={urllib.parse.quote(symbol)}&requestMethod=itv&noform=1&partnerId=2"
           "&fund=1&exthrs=1&output=json")
    q = _get_json(url)["FormattedQuoteResult"]["FormattedQuote"][0]
    ltp = _f(q.get("last"))
    if q.get("code") not in (0, "0") or ltp is None:
        raise FeedError(f"cnbc {symbol}: no price ({q.get('code')})")
    chg = _f(q.get("change"))
    prev = round(ltp - chg, 4) if chg is not None else _f(q.get("previous_day_closing"))
    alt = q.get("altSymbol")
    return {
        "source": "cnbc",
        "ltp": ltp,
        "open": _f(q.get("open")),
        "high": _f(q.get("high")),
        "low": _f(q.get("low")),
        "prev_close": prev,
        "contract": alt if alt and alt != symbol else None,
        "contract_name": q.get("name"),
        "expiry": (q.get("expiration_date") or "")[:10] or None,
        "volume": _f(q.get("volume")),
        "last_trade": _cnbc_time(q["last_time"]),
    }


def _yahoo_chart(symbol: str, rng: str, interval: str) -> dict:
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}"
           f"?interval={interval}&range={rng}")
    r = _get_json(url)["chart"]
    if r.get("error") or not r.get("result"):
        raise FeedError(f"yahoo {symbol}: {r.get('error')}")
    return r["result"][0]


def yahoo_quote(symbol: str) -> dict:
    m = _yahoo_chart(symbol, "1d", "5m")["meta"]
    if _f(m.get("regularMarketPrice")) is None:
        raise FeedError(f"yahoo {symbol}: no price")
    return {
        "source": "yahoo",
        "ltp": _f(m["regularMarketPrice"]),
        "open": None,
        "high": _f(m.get("regularMarketDayHigh")),
        "low": _f(m.get("regularMarketDayLow")),
        "prev_close": _f(m.get("previousClose") or m.get("chartPreviousClose")),
        "contract": None,
        "contract_name": m.get("longName") or m.get("shortName"),
        "expiry": None,
        "volume": _f(m.get("regularMarketVolume")),
        "last_trade": dt.datetime.fromtimestamp(m["regularMarketTime"], dt.UTC),
    }


# --------------------------------------------------------------------- quote
def choose(cnbc: dict | None, yahoo: dict | None, is_open: bool = True) -> tuple[dict, dict | None]:
    """(served, other). CNBC unless it is missing, or -- market open -- frozen >20 min
    behind Yahoo. Off-hours both sit on the last close at different stamps, which
    means nothing."""
    if cnbc and yahoo:
        lag = (yahoo["last_trade"] - cnbc["last_trade"]).total_seconds()
        return (yahoo, cnbc) if is_open and lag > STALE_GAP_S else (cnbc, yahoo)
    if cnbc or yahoo:
        return (cnbc or yahoo), None
    raise FeedError("no source answered")


def _attempt(fn, *a) -> tuple[dict | None, str | None]:
    try:
        return fn(*a), None
    except Exception as e:  # noqa: BLE001 -- any parse/network fault is "source down"
        return None, str(e)[:160]


def _build(key: str, c, ce, y, ye, now_m: float) -> dict:
    errors = {k: v for k, v in (("cnbc", ce), ("yahoo", ye)) if v}
    if errors:
        log.warning("global_source_failed", key=key, **errors)
    state = session_state(key)
    slot = _q.setdefault(key, {"t": float("-inf"), "val": None, "good": None, "good_t": None})
    try:
        served, other = choose(c, y, state == "open")
    except FeedError:
        good, good_t = slot["good"], slot["good_t"]
        if good and good_t is not None and now_m - good_t < LAST_GOOD_MAX_S:
            val = {**good, "stale": True, "errors": errors, "session": state}
            slot.update(t=now_m, val=val)
            return val
        msg = f"{key} unavailable: " + "; ".join(f"{k}: {v}" for k, v in errors.items())
        slot.update(t=now_m, val={"error": msg})
        return slot["val"]

    ltp, prev = served["ltp"], served["prev_close"]
    gap = (100 * abs(ltp - other["ltp"]) / ltp) if other and other["ltp"] else None
    val = {
        **{k: v for k, v in served.items() if k != "last_trade"},
        "last_trade": served["last_trade"].astimezone(IST).isoformat(timespec="seconds"),
        "change": round(ltp - prev, 2) if prev else None,
        "change_pct": round(100 * (ltp - prev) / prev, 2) if prev else None,
        "session": state,
        "check": {
            "source": other["source"],
            "ltp": other["ltp"],
            "gap_pct": round(gap, 2),
            "disagree": gap > DISAGREE_PCT,
        } if other else None,
        "stale": False,
        "errors": errors,
    }
    slot.update(t=now_m, val=val, good=val, good_t=now_m)
    return val


def quotes(keys: list[str] | None = None) -> dict[str, dict]:
    """key -> quote, or {"error": ...} for one that neither feed answered. Every
    source for every key is asked at once; shared across viewers for 15s."""
    keys = keys or list(SPECS)
    now_m = time.monotonic()
    with _lock:
        due = [k for k in keys if now_m - _q.get(k, {}).get("t", float("-inf")) >= QUOTE_TTL_S]
    if due:
        with ThreadPoolExecutor(2 * len(due)) as ex:
            fut = {
                k: (ex.submit(_attempt, cnbc_quote, SPECS[k]["cnbc"]),
                    ex.submit(_attempt, yahoo_quote, SPECS[k]["yahoo"]))
                for k in due
            }
            got = {k: (fc.result(), fy.result()) for k, (fc, fy) in fut.items()}
        now_m = time.monotonic()
        with _lock:
            for k, ((c, ce), (y, ye)) in got.items():
                _build(k, c, ce, y, ye, now_m)
    with _lock:
        return {k: _q[k]["val"] for k in keys}


def brent_quote() -> dict:
    q = quotes(["brent"])["brent"]
    if "error" in q:
        raise FeedError(q["error"])
    return q


# ------------------------------------------------------------------ intraday
def _bars_5m(pts: list[tuple[dt.datetime, float]], key: str = "brent") -> dict:
    """The last bar's session at 5-minute closes, times in IST like the Kite tiles."""
    if not pts:
        raise FeedError("no bars")
    spec = SPECS[key]
    o, c = spec["session"]
    last = pts[-1][0].astimezone(spec["tz"])
    start = last.replace(hour=o.hour, minute=o.minute, second=0, microsecond=0)
    if last < start:
        start -= dt.timedelta(days=1)
    end = start.replace(hour=c.hour, minute=c.minute)
    buckets: dict[dt.datetime, float] = {}
    for t, v in pts:
        if start <= t < end:
            buckets[t.replace(minute=t.minute - t.minute % 5, second=0, microsecond=0)] = v
    keys = sorted(buckets)
    if not keys:
        raise FeedError("no bars in session")
    return {
        "date": start.date().isoformat(),
        "t": [k.astimezone(IST).strftime("%H:%M") for k in keys],
        "close": [buckets[k] for k in keys],
    }


def cnbc_bars(key: str) -> dict:
    sym = urllib.parse.quote(SPECS[key]["cnbc"])
    d = _get_json(f"https://ts-api.cnbc.com/harmony/app/charts/1D.json?symbol={sym}")
    pts = [
        (dt.datetime.fromtimestamp(b["tradeTimeinMills"] / 1000, dt.UTC), float(b["close"]))
        for b in d["barData"]["priceBars"]
        if b.get("close") not in (None, "")
    ]
    return {**_bars_5m(pts, key), "source": "cnbc"}


def yahoo_bars(key: str) -> dict:
    r = _yahoo_chart(SPECS[key]["yahoo"], "5d", "5m")
    closes = r["indicators"]["quote"][0]["close"]
    pts = [
        (dt.datetime.fromtimestamp(t, dt.UTC), v)
        for t, v in zip(r.get("timestamp") or [], closes)
        if v is not None
    ]
    return {**_bars_5m(pts, key), "source": "yahoo"}


def intraday(key: str) -> dict | None:
    """CNBC's 1-minute bars cut to 5 minutes, else Yahoo's 5-minute. Cached 60s."""
    with _lock:
        slot = _b.get(key)
        if slot and time.monotonic() - slot["t"] < BARS_TTL_S:
            return slot["val"]
    val = None
    for fn in (cnbc_bars, yahoo_bars):
        try:
            val = fn(key)
            break
        except Exception as e:  # noqa: BLE001
            log.warning("global_bars_failed", key=key, source=fn.__name__, error=str(e)[:160])
    if val is not None:
        with _lock:
            _b[key] = {"t": time.monotonic(), "val": val}
    return val

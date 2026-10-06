"""Brent crude from outside Kite: ICE Brent front month, two independent free feeds.

WHY THIS EXISTS
---------------
Kite lists no Brent. MCX CRUDEOIL settles on NYMEX WTI, and on 2026-10-06 the
Brent-WTI spread was ~$11 (Brent ~$100, WTI ~$89), so a "Brent" tile fed from MCX was
wrong by more than 10%. Brent is therefore the one tile on the board that does not
come from Kite.

TWO SOURCES, CROSS-CHECKED
--------------------------
    cnbc   quote.cnbc.com / ts-api.cnbc.com, symbol @LCO.1 -- ICE Brent front month,
           names the contract (LCOZ6) and its expiry; 1-minute bars. PRIMARY.
    yahoo  query1.finance.yahoo.com chart API, BZ=F -- NYMEX Brent Last Day Financial,
           which cash-settles on ICE Brent, so it prints the same price. FALLBACK.

Both are unofficial endpoints with no key and no contract, which is exactly why there
are two. Each refresh asks both (in parallel, ~0.3s), then:
  * serves CNBC unless it failed or its last trade is >20 min older than Yahoo's;
  * reports the other source's price and flags `disagree` beyond 0.75% -- one of them
    has rolled contract or frozen, and the tile says so instead of picking silently;
  * if both fail, serves the last good quote for up to 30 minutes, marked stale;
    after that the tile shows the error. A number that has quietly stopped is worse
    than no number.

Front-month rolls happen on the feeds' own schedule (CNBC's @LCO.1 moved to Dec'26
ahead of the Nov contract's 2026-09-30 expiry). The contract is shown on the tile.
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
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/129.0 Safari/537.36")
DISAGREE_PCT = 0.75
STALE_GAP_S = 20 * 60
LAST_GOOD_MAX_S = 30 * 60

_qlock = threading.Lock()
_q: dict = {"t": float("-inf"), "val": None, "good": None, "good_t": None}
_block = threading.Lock()
_b: dict = {"t": float("-inf"), "val": None}


class FeedError(RuntimeError):
    pass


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
        return float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------- sources
def cnbc_quote() -> dict:
    url = ("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?"
           "symbols=%40LCO.1&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json")
    q = _get_json(url)["FormattedQuoteResult"]["FormattedQuote"][0]
    if q.get("code") not in (0, "0") or _f(q.get("last")) is None:
        raise FeedError(f"cnbc: no price ({q.get('code')})")
    ts = dt.datetime.fromisoformat(q["last_time"])
    return {
        "source": "cnbc",
        "ltp": _f(q["last"]),
        "open": _f(q.get("open")),
        "high": _f(q.get("high")),
        "low": _f(q.get("low")),
        "prev_close": _f(q.get("previous_day_closing")),
        "contract": q.get("altSymbol"),
        "contract_name": q.get("name"),
        "expiry": (q.get("expiration_date") or "")[:10] or None,
        "volume": _f(q.get("volume")),
        "last_trade": ts,
    }


def _yahoo_chart(rng: str, interval: str) -> dict:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/BZ%3DF?interval={interval}&range={rng}"
    r = _get_json(url)["chart"]
    if r.get("error") or not r.get("result"):
        raise FeedError(f"yahoo: {r.get('error')}")
    return r["result"][0]


def yahoo_quote() -> dict:
    m = _yahoo_chart("1d", "5m")["meta"]
    if _f(m.get("regularMarketPrice")) is None:
        raise FeedError("yahoo: no price")
    return {
        "source": "yahoo",
        "ltp": _f(m["regularMarketPrice"]),
        "open": None,
        "high": _f(m.get("regularMarketDayHigh")),
        "low": _f(m.get("regularMarketDayLow")),
        "prev_close": _f(m.get("previousClose") or m.get("chartPreviousClose")),
        "contract": "BZ=F",
        "contract_name": m.get("longName"),
        "expiry": None,
        "volume": _f(m.get("regularMarketVolume")),
        "last_trade": dt.datetime.fromtimestamp(m["regularMarketTime"], dt.UTC),
    }


# ------------------------------------------------------------------ sessions
def session_state(now: dt.datetime | None = None) -> str:
    """ICE Brent: 01:00-23:00 London Mon-Fri, opening 23:00 Sunday. Holidays unknown;
    on one the quote stops moving and the last-trade time shows it."""
    t = (now or dt.datetime.now(dt.UTC)).astimezone(LONDON)
    wd, hm = t.weekday(), t.time()
    if wd == 6:
        return "open" if hm >= dt.time(23, 0) else "closed"
    if wd == 5:
        return "closed"
    return "open" if dt.time(1, 0) <= hm < dt.time(23, 0) else "closed"


# --------------------------------------------------------------------- quote
def choose(cnbc: dict | None, yahoo: dict | None) -> tuple[dict, dict | None]:
    """(served, other). CNBC unless it is missing or >20 min staler than Yahoo."""
    if cnbc and yahoo:
        lag = (yahoo["last_trade"] - cnbc["last_trade"]).total_seconds()
        return (yahoo, cnbc) if lag > STALE_GAP_S else (cnbc, yahoo)
    if cnbc or yahoo:
        return (cnbc or yahoo), None
    raise FeedError("no source answered")


def _attempt(fn) -> tuple[dict | None, str | None]:
    try:
        return fn(), None
    except Exception as e:  # noqa: BLE001 -- any parse/network fault is "source down"
        return None, str(e)[:160]


def brent_quote() -> dict:
    """The Brent tile's quote. Shared across viewers for 15s."""
    with _qlock:
        if time.monotonic() - _q["t"] < 15 and _q["val"] is not None:
            return _q["val"]
    with ThreadPoolExecutor(2) as ex:
        fc, fy = ex.submit(_attempt, cnbc_quote), ex.submit(_attempt, yahoo_quote)
        (c, ce), (y, ye) = fc.result(), fy.result()
    errors = {k: v for k, v in (("cnbc", ce), ("yahoo", ye)) if v}
    if errors:
        log.warning("brent_source_failed", **errors)
    now_m = time.monotonic()
    try:
        served, other = choose(c, y)
    except FeedError:
        with _qlock:
            good, good_t = _q["good"], _q["good_t"]
        if good and good_t is not None and now_m - good_t < LAST_GOOD_MAX_S:
            val = {**good, "stale": True, "errors": errors}
            with _qlock:
                _q.update(t=now_m, val=val)
            return val
        raise FeedError("Brent unavailable: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))

    ltp, prev = served["ltp"], served["prev_close"]
    gap = (100 * abs(ltp - other["ltp"]) / ltp) if other and other["ltp"] else None
    val = {
        **{k: v for k, v in served.items() if k != "last_trade"},
        "last_trade": served["last_trade"].astimezone(IST).isoformat(timespec="seconds"),
        "change": round(ltp - prev, 2) if prev else None,
        "change_pct": round(100 * (ltp - prev) / prev, 2) if prev else None,
        "session": session_state(),
        "check": {
            "source": other["source"],
            "ltp": other["ltp"],
            "gap_pct": round(gap, 2),
            "disagree": gap > DISAGREE_PCT,
        } if other else None,
        "stale": False,
        "errors": errors,
    }
    with _qlock:
        _q.update(t=now_m, val=val, good=val, good_t=now_m)
    return val


# ------------------------------------------------------------------ intraday
def _session_start(last: dt.datetime) -> dt.datetime:
    """01:00 London on the last bar's trading day (the Sunday-evening open folds into
    Monday's)."""
    lon = last.astimezone(LONDON)
    start = lon.replace(hour=1, minute=0, second=0, microsecond=0)
    if lon < start:
        start -= dt.timedelta(days=1)
    return start


def _bars_5m(pts: list[tuple[dt.datetime, float]]) -> dict:
    """Today's session at 5-minute closes, times in IST like the Kite tiles."""
    if not pts:
        raise FeedError("no bars")
    start = _session_start(pts[-1][0])
    last_per_bucket: dict[dt.datetime, float] = {}
    for t, c in pts:
        if t >= start:
            last_per_bucket[t.replace(minute=t.minute - t.minute % 5, second=0, microsecond=0)] = c
    keys = sorted(last_per_bucket)
    return {
        "date": start.astimezone(IST).date().isoformat(),
        "t": [k.astimezone(IST).strftime("%H:%M") for k in keys],
        "close": [last_per_bucket[k] for k in keys],
    }


def cnbc_bars() -> dict:
    d = _get_json("https://ts-api.cnbc.com/harmony/app/charts/1D.json?symbol=%40LCO.1")
    pts = [
        (dt.datetime.fromtimestamp(b["tradeTimeinMills"] / 1000, dt.UTC), float(b["close"]))
        for b in d["barData"]["priceBars"]
        if b.get("close") not in (None, "")
    ]
    return {**_bars_5m(pts), "source": "cnbc"}


def yahoo_bars() -> dict:
    r = _yahoo_chart("2d", "5m")
    closes = r["indicators"]["quote"][0]["close"]
    pts = [
        (dt.datetime.fromtimestamp(t, dt.UTC), c)
        for t, c in zip(r.get("timestamp") or [], closes)
        if c is not None
    ]
    return {**_bars_5m(pts), "source": "yahoo"}


def brent_intraday() -> dict | None:
    """CNBC's 1-minute bars cut to 5 minutes, else Yahoo's 5-minute. Cached 60s."""
    with _block:
        if time.monotonic() - _b["t"] < 60 and _b["val"] is not None:
            return _b["val"]
    val = None
    for fn in (cnbc_bars, yahoo_bars):
        try:
            val = fn()
            break
        except Exception as e:  # noqa: BLE001
            log.warning("brent_bars_failed", source=fn.__name__, error=str(e)[:160])
    if val is not None:
        with _block:
            _b.update(t=time.monotonic(), val=val)
    return val

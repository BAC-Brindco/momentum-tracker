"""Live quotes from Zerodha Kite Connect.

WHAT THIS IS, AND IS NOT
------------------------
The tracker is an end-of-day scanner: the shortlist, the signals and every indicator
are computed on closed sessions from the nse-eod gold panel, and NOTHING here changes
that. Live quotes are a display layer on top -- the price now, today's forming
candle on the chart, the move since yesterday's close -- so a name on the shortlist can
be read against where it is trading rather than where it closed.

AUTH, HONESTLY
--------------
A Kite access token is valid for one trading day and dies around 07:30 IST the next
morning. There is no refresh flow: a human logs in through Zerodha each morning and
the redirect carries a single-use request_token, exchanged with the API secret for the
access token. So the token comes from, in order:

    1. KITE_TOKEN_FILE  -- the JSON the Strategy_3 live harness's kite_session.py
                           caches, so one morning login serves both apps
    2. the tracker's own state file, written by POST /api/live/session when the token
       is pasted into the Live panel
    3. momentum.kite_session in the database -- how the DEPLOYED dashboard gets it:
       the workstation runs `cli.py push-kite-token` after the morning login, since a
       Render container's disk does not survive its own cold starts

The API key and secret come from KITE_API_KEY / KITE_API_SECRET (process environment,
then HKCU\\Environment, which is where `setx` put them).

Plain HTTPS against api.kite.trade rather than the kiteconnect package: two endpoints
are used, and a dependency that pulls in Twisted for websockets is not worth two GETs.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import structlog

from app.config import PROJECT_ROOT, Settings, get_settings

log = structlog.get_logger(__name__)

API = "https://api.kite.trade"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LOCAL_TOKEN = PROJECT_ROOT / "logs" / "kite_token.json"

_lock = threading.Lock()
_last: dict = {"t": float("-inf"), "key": None, "val": None}


class KiteError(RuntimeError):
    pass


# --------------------------------------------------------------- credentials
def _env_or_registry(name: str) -> str | None:
    v = os.environ.get(name)
    if v:
        return v.strip()
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0]).strip() or None
    except Exception:  # noqa: BLE001 -- not Windows, or not set
        return None


def _clean(v: str | None) -> str | None:
    # Secrets pasted through a Windows pipe arrive with a BOM or a trailing CRLF, and
    # an HTTP header cannot carry either (latin-1 only) -- seen 2026-09-28 in CI.
    v = (v or "").replace("﻿", "").strip()
    return v or None


def api_key(s: Settings) -> str | None:
    """Env / registry first; else the key stored beside the day's token in
    momentum.kite_session (migration 010), which is how Render gets it."""
    k = _clean(s.kite_api_key) or _clean(_env_or_registry("KITE_API_KEY"))
    if k:
        return k
    try:
        from app.db import fetch_one

        r = fetch_one(
            "SELECT api_key FROM momentum.kite_session "
            "WHERE to_regclass('momentum.kite_session') IS NOT NULL AND id = 1",
            settings=s,
        )
        return _clean(r["api_key"]) if r and r.get("api_key") else None
    except Exception:  # noqa: BLE001 -- no table, or no api_key column yet
        return None


def api_secret(s: Settings) -> str | None:
    return _clean(s.kite_api_secret) or _clean(_env_or_registry("KITE_API_SECRET"))


def _token_paths(s: Settings) -> list[Path]:
    paths = [LOCAL_TOKEN]
    if s.kite_token_file:
        paths.insert(0, Path(s.kite_token_file))
    return paths


def _stale(saved_ist: dt.datetime | None) -> bool:
    """Tokens die ~07:30 IST. Anything saved before the most recent 07:30 is dead."""
    if saved_ist is None:
        return False  # unknown age: let the API be the judge
    now = dt.datetime.now(IST)
    cutoff = now.replace(hour=7, minute=30, second=0, microsecond=0)
    if now < cutoff:
        cutoff -= dt.timedelta(days=1)
    return saved_ist < cutoff


# t=None, not 0.0: time.monotonic() counts from boot, and on a freshly booted CI VM it
# is under 60s -- so a 0.0 stamp made the empty cache look fresh and the token was
# never read (the 2026-09-28 "no valid token" failure in GitHub Actions).
_db_tok: dict = {"t": None, "val": None}


def _db_token(s: Settings) -> tuple[str, dt.datetime] | None:
    """The token the workstation published to momentum.kite_session (migration 005).
    Cached for 60s; a database without the table simply has no token here."""
    if _db_tok["t"] is not None and time.monotonic() - _db_tok["t"] < 60:
        return _db_tok["val"]
    val = None
    try:
        from app.db import fetch_one

        r = fetch_one(
            "SELECT access_token, saved_at FROM momentum.kite_session "
            "WHERE to_regclass('momentum.kite_session') IS NOT NULL AND id = 1",
            settings=s,
        )
        if r and r["access_token"]:
            val = (r["access_token"], r["saved_at"].astimezone(IST))
    except Exception:  # noqa: BLE001 -- no table (local DB) or no connection
        val = None
    _db_tok.update(t=time.monotonic(), val=val)
    return val


def access_token(s: Settings) -> tuple[str | None, str | None]:
    """(token, source). The freshest non-stale token across the known sources:
    the Strategy_3 token file, the tracker's own file, and the cloud table."""
    best: tuple[dt.datetime, str, str] | None = None
    dbt = _db_token(s)
    if dbt and not _stale(dbt[1]):
        best = (dbt[1], dbt[0], "database (momentum.kite_session)")
    for p in _token_paths(s):
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        tok = d.get("access_token")
        if not tok:
            continue
        saved = None
        for k in ("saved_ist", "saved_utc"):
            if d.get(k):
                try:
                    saved = dt.datetime.fromisoformat(d[k]).astimezone(IST)
                    break
                except ValueError:
                    pass
        if _stale(saved):
            continue
        stamp = saved or dt.datetime.min.replace(tzinfo=IST)
        if best is None or stamp > best[0]:
            best = (stamp, tok, str(p))
    return (best[1], best[2]) if best else (None, None)


# --------------------------------------------------------------------- HTTP
def _call(path: str, s: Settings, params: list[tuple[str, str]] | None = None,
          data: dict | None = None, auth: bool = True) -> dict:
    key = api_key(s)
    if not key:
        raise KiteError("KITE_API_KEY is not set")
    headers = {"X-Kite-Version": "3"}
    if auth:
        tok, _src = access_token(s)
        if not tok:
            raise KiteError("no valid Kite access token for today -- log in")
        headers["Authorization"] = f"token {key}:{tok}"
    url = API + path + (("?" + urllib.parse.urlencode(params)) if params else "")
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            out = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("message") or str(e)
        except Exception:  # noqa: BLE001
            msg = str(e)
        raise KiteError(f"Kite {e.code}: {msg}") from e
    if out.get("status") != "success":
        raise KiteError(out.get("message") or "Kite call failed")
    return out["data"]


# -------------------------------------------------------------------- market
def market_state(now: dt.datetime | None = None) -> str:
    """'pre' / 'open' / 'closed'. Weekends are closed; exchange holidays are not
    known here, and on one the quotes simply stop changing."""
    now = (now or dt.datetime.now(IST)).astimezone(IST)
    if now.weekday() >= 5:
        return "closed"
    t = now.time()
    if dt.time(9, 0) <= t < dt.time(9, 15):
        return "pre"
    if dt.time(9, 15) <= t <= dt.time(15, 30):
        return "open"
    return "closed"


def status(s: Settings | None = None) -> dict:
    s = s or get_settings()
    key = api_key(s)
    tok, src = access_token(s)
    out = {
        "configured": bool(key),
        "has_secret": bool(api_secret(s)),
        "token": bool(tok),
        "token_source": src,
        "market": market_state(),
        "poll_seconds": s.kite_poll_seconds,
        "login_url": (
            f"https://kite.zerodha.com/connect/login?v=3&api_key={key}" if key else None
        ),
        "user": None,
        "error": None,
    }
    if key and tok:
        try:
            p = _call("/user/profile", s)
            out["user"] = p.get("user_name")
        except KiteError as exc:
            out["token"] = False
            out["error"] = str(exc)
    return out


def push_token(s: Settings | None = None) -> dict:
    """Publish today's token to the cloud table over PUBLISH_DSN (workstation only)."""
    import psycopg

    s = s or get_settings()
    if not s.publish_dsn:
        raise KiteError("PUBLISH_DSN is not set; there is no cloud database to push to")
    tok, src = access_token(s)
    if not tok or (src or "").startswith("database"):
        # Never re-push what came from the cloud itself: only a local login is news.
        paths = [p for p in _token_paths(s)]
        tok = None
        for p in paths:
            try:
                d = json.loads(Path(p).read_text())
            except (OSError, ValueError):
                continue
            saved = d.get("saved_ist") or d.get("saved_utc")
            when = dt.datetime.fromisoformat(saved).astimezone(IST) if saved else None
            if d.get("access_token") and not _stale(when):
                tok, src = d["access_token"], str(p)
                break
    if not tok:
        raise KiteError("no valid local Kite token for today -- log in first")
    user = None
    try:
        key = api_key(s)
        req = urllib.request.Request(
            API + "/user/profile",
            headers={"X-Kite-Version": "3", "Authorization": f"token {key}:{tok}"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            user = json.loads(resp.read())["data"].get("user_name")
    except Exception as exc:  # noqa: BLE001
        raise KiteError(f"the local token was rejected by Kite: {exc}") from exc
    with psycopg.connect(s.publish_dsn, autocommit=True) as c:
        c.execute(
            """
            INSERT INTO momentum.kite_session (id, access_token, user_name, api_key, saved_at)
            VALUES (1, %s, %s, %s, now())
            ON CONFLICT (id) DO UPDATE
               SET access_token = EXCLUDED.access_token,
                   user_name = EXCLUDED.user_name,
                   api_key = EXCLUDED.api_key, saved_at = now()
            """,
            (tok, user, key),
        )
    log.info("kite_token_pushed", source=src, user=user)
    return {"source": src, "user": user}


def create_session(request_token: str, s: Settings | None = None) -> dict:
    """Exchange a request_token from the Kite login redirect for an access token."""
    s = s or get_settings()
    key, secret = api_key(s), api_secret(s)
    if not (key and secret):
        raise KiteError("KITE_API_KEY and KITE_API_SECRET are both required to log in")
    rt = request_token.strip()
    if "request_token=" in rt:
        rt = urllib.parse.parse_qs(urllib.parse.urlparse(rt).query).get(
            "request_token", [""]
        )[0]
    if not rt:
        raise KiteError("no request_token in what was pasted")
    checksum = hashlib.sha256((key + rt + secret).encode()).hexdigest()
    d = _call(
        "/session/token", s,
        data={"api_key": key, "request_token": rt, "checksum": checksum}, auth=False,
    )
    LOCAL_TOKEN.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_TOKEN.write_text(json.dumps({
        "access_token": d["access_token"],
        "saved_ist": dt.datetime.now(IST).isoformat(timespec="seconds"),
    }, indent=2))
    log.info("kite_session_created", user=d.get("user_name"))
    return {"user": d.get("user_name")}


def quotes(symbols: list[str], s: Settings | None = None) -> dict:
    """Live quote per NSE symbol. Throttled to one Kite call per 2s per symbol set,
    since Kite rate-limits /quote to about one request a second."""
    s = s or get_settings()
    syms = sorted({x.strip().upper() for x in symbols if x and x.strip()})[:500]
    key = ",".join(syms)
    with _lock:
        if _last["key"] == key and time.monotonic() - _last["t"] < 2.0:
            return _last["val"]
    data = _call("/quote", s, params=[("i", f"NSE:{x}") for x in syms]) if syms else {}
    # Kite lists non-EQ series with a suffix: SME names as DPEL-SM / -ST, trade-to-
    # trade names as X-BE / X-BZ. Anything the plain ticker missed is retried once
    # under those, and mapped back to the ticker the tracker uses.
    miss = [x for x in syms if f"NSE:{x}" not in data]
    if miss:
        alt = [f"NSE:{x}-{sfx}" for x in miss for sfx in ("SM", "ST", "BE", "BZ")]
        try:
            for k, q in _call("/quote", s, params=[("i", a) for a in alt]).items():
                base = k.split(":", 1)[1].rsplit("-", 1)[0]
                data.setdefault(f"NSE:{base}", q)
        except KiteError as exc:
            log.warning("kite_suffix_retry_failed", error=str(exc))
    out: dict[str, dict] = {}
    for k, q in data.items():
        sym = k.split(":", 1)[1]
        ohlc = q.get("ohlc") or {}
        prev = ohlc.get("close")
        ltp = q.get("last_price")
        out[sym] = {
            "ltp": ltp,
            "open": ohlc.get("open"),
            "high": ohlc.get("high"),
            "low": ohlc.get("low"),
            "prev_close": prev,
            "change": round(ltp - prev, 2) if ltp is not None and prev else None,
            "change_pct": round(100 * (ltp - prev) / prev, 2) if ltp is not None and prev else None,
            "volume": q.get("volume"),
            "last_trade_time": q.get("last_trade_time"),
            "upper_circuit": q.get("upper_circuit_limit"),
            "lower_circuit": q.get("lower_circuit_limit"),
        }
    val = {
        "as_of": dt.datetime.now(IST).isoformat(timespec="seconds"),
        "market": market_state(),
        "quotes": out,
        "missing": [x for x in syms if x not in out],
    }
    with _lock:
        _last.update(t=time.monotonic(), key=key, val=val)
    return val

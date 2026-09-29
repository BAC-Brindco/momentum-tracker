"""Unattended daily Kite Connect login with TOTP, for the tracker's own Kite app.

WHY
---
A Kite access token dies around 07:30 IST every morning and Zerodha has no refresh
flow. This performs the same login a browser does -- user id + password, the TOTP
second factor, then Kite Connect's authorise redirect -- and stores the day's token,
with the API key it belongs to, in momentum.kite_session. The daily scan, kite-sync
and the Render dashboard's live quotes all read it from there.

It runs in GitHub Actions ("Kite login" workflow, and as the first step of the daily
scan). Credentials are GitHub secrets and are never written to the repo or the DB:

    KITE_API_KEY, KITE_API_SECRET   the TRACKER's Kite Connect app (separate from the
                                    Strategy_3 live-test app, so neither login
                                    invalidates the other's session)
    KITE_USER_ID                    Zerodha client id
    KITE_PASSWORD                   Zerodha password
    KITE_TOTP_SECRET                the base32 key behind the authenticator app

THE FLOW
    POST kite.zerodha.com/api/login          -> request_id
    POST kite.zerodha.com/api/twofa          -> session cookies   (TOTP)
    GET  kite.zerodha.com/connect/login?..   -> redirects; the last Location carries
                                                ?request_token=.. for the app's
                                                redirect URL, which is never fetched
    POST api.kite.trade/session/token        -> access_token

A brand-new Kite app shows a one-time "Authorise" page before it redirects. That page
cannot be answered here; the error says to open the app's login URL once in a browser.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import http.cookiejar
import json
import os
import struct
import time
import urllib.error
import urllib.parse
import urllib.request

import structlog

from app.config import Settings, get_settings

from . import live

log = structlog.get_logger(__name__)

WEB = "https://kite.zerodha.com"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0 Safari/537.36")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def totp(secret: str, at: float | None = None, step: int = 30, digits: int = 6) -> str:
    """RFC 6238 TOTP (SHA-1), what every authenticator app computes."""
    s = secret.replace(" ", "").upper()
    key = base64.b32decode(s + "=" * (-len(s) % 8))
    counter = int((time.time() if at is None else at) // step)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def _env(name: str) -> str | None:
    return live._clean(os.environ.get(name))


def request_token(user_id: str, password: str, totp_secret: str, api_key: str) -> str:
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), _NoRedirect)
    hdr = {"User-Agent": UA, "X-Kite-Version": "3"}

    def post(url: str, data: dict) -> dict:
        req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), headers=hdr)
        try:
            with op.open(req, timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("message")
            except Exception:  # noqa: BLE001
                msg = None
            step = url.rsplit("/", 1)[-1]
            raise live.KiteError(f"Kite {step} refused ({e.code}): {msg or 'no message'}") from e

    # Prime the Connect session first, as a browser does: Kite ties the later
    # authorise redirect to it (the Strategy_3 live harness does the same).
    try:
        op.open(urllib.request.Request(f"{WEB}/connect/login?v=3&api_key={api_key}",
                                       headers={"User-Agent": UA}), timeout=20)
    except urllib.error.HTTPError:
        pass  # a redirect to the login page is the expected answer
    d = post(f"{WEB}/api/login", {"user_id": user_id, "password": password})
    data = d.get("data") or {}
    rid = data["request_id"]
    # Which second factor Kite asks for. "totp" is an external authenticator;
    # "app_code" is what Kite reports for accounts whose authenticator was set up
    # through the Kite app -- both accept the same RFC 6238 code from the seed, which
    # is how the Strategy_3 live harness logs in daily. Anything else (sms only) has
    # no seed to compute from.
    twofa_type = data.get("twofa_type") or "totp"
    types = data.get("twofa_types") or [twofa_type]
    log.info("kite_twofa_types", types=types, using=twofa_type, status=data.get("twofa_status"))
    if twofa_type not in ("totp", "app_code"):
        raise live.KiteError(
            f"this Zerodha account's 2FA is {twofa_type!r} (offers {types}); enable an "
            "external authenticator (TOTP) in Kite > Profile > Password & Security"
        )
    # A code about to roll over can be stale by the time Kite checks it.
    if 30 - (time.time() % 30) < 3:
        time.sleep(4)
    post(f"{WEB}/api/twofa", {"user_id": user_id, "request_id": rid,
                              "twofa_value": totp(totp_secret), "twofa_type": twofa_type,
                              "skip_session": ""})

    url = f"{WEB}/connect/login?v=3&api_key={api_key}"
    for _hop in range(10):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with op.open(req, timeout=20) as r:
                loc = r.headers.get("Location")
                if not loc:
                    raise live.KiteError(
                        "Kite Connect showed a page instead of redirecting. For a new app "
                        "this is the one-time Authorise screen: open "
                        f"{WEB}/connect/login?v=3&api_key={api_key} in a browser once, "
                        "log in and click Authorise, then re-run."
                    )
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308):
                raise live.KiteError(f"Kite Connect authorise step: HTTP {e.code}") from e
            loc = e.headers.get("Location")
        loc = urllib.parse.urljoin(url, loc)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
        if q.get("request_token"):
            return q["request_token"][0]
        if q.get("status") == ["error"] or "error" in q:
            raise live.KiteError(f"Kite Connect redirected with an error: {loc}")
        url = loc
    raise live.KiteError("no request_token after 10 redirects")


# Two, not three: Zerodha's lockout threshold is not published, and the second
# failure is already enough to say the seed or password is wrong rather than flaky.
MAX_DAILY_FAILURES = 2


def _failures_today(s: Settings) -> int:
    """Failed automated logins since 00:00 IST. 0 where the table is absent."""
    from app.db import fetch_one

    midnight = dt.datetime.now(live.IST).replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        r = fetch_one(
            "SELECT count(*) AS n FROM momentum.kite_login_attempt WHERE NOT ok AND at >= %s",
            (midnight,), settings=s,
        )
        return int(r["n"]) if r else 0
    except Exception:  # noqa: BLE001 -- no table (local DB): no breaker, as before
        return 0


def _attempt(ok: bool, error: str | None, s: Settings) -> None:
    from app.db import connection

    try:
        with connection(s, writable=True) as c, c.cursor() as cur:
            cur.execute("INSERT INTO momentum.kite_login_attempt (ok, error) VALUES (%s, %s)",
                        (ok, (error or "")[:500] or None))
    except Exception as exc:  # noqa: BLE001
        log.warning("kite_login_attempt_not_recorded", error=str(exc))


def login(s: Settings | None = None, force: bool = False) -> dict:
    """Make sure today's token for the tracker's app is in momentum.kite_session.
    A no-op when the stored token still works (unless force)."""
    s = s or get_settings()
    api_key, api_secret = _env("KITE_API_KEY"), _env("KITE_API_SECRET")
    uid, pwd, sec = _env("KITE_USER_ID"), _env("KITE_PASSWORD"), _env("KITE_TOTP_SECRET")
    missing = [n for n, v in (("KITE_API_KEY", api_key), ("KITE_API_SECRET", api_secret),
                              ("KITE_USER_ID", uid), ("KITE_PASSWORD", pwd),
                              ("KITE_TOTP_SECRET", sec)) if not v]
    if missing:
        raise live.KiteError("cannot log in to Kite: missing " + ", ".join(missing))

    if not force:
        stored = live.stored_session(s)
        if stored and stored["api_key"] == api_key and not live._stale(stored["saved_at"]):
            try:
                live._kite_get("/user/profile", api_key, stored["access_token"])
                log.info("kite_login_skipped", reason="stored token still valid")
                return {"status": "valid", "user": stored.get("user_name")}
            except live.KiteError:
                pass  # expired early, or revoked: log in again

    fails = _failures_today(s)
    if fails >= MAX_DAILY_FAILURES and not force:
        raise live.KiteError(
            f"login breaker open: {fails} failed Kite logins today, so no automated "
            "retry (Zerodha locks the account after a few bad 2FA codes). Fix the cause, "
            "then run the 'Kite login' workflow with force, or `cli.py kite-login --force`."
        )
    try:
        rt = request_token(uid, pwd, sec, api_key)
        checksum = hashlib.sha256((api_key + rt + api_secret).encode()).hexdigest()
        d = live._call("/session/token", s, auth=False, api_key_override=api_key,
                       data={"api_key": api_key, "request_token": rt, "checksum": checksum})
    except Exception as exc:
        _attempt(False, f"{type(exc).__name__}: {exc}", s)
        raise
    _attempt(True, None, s)
    live.store_session(d["access_token"], d.get("user_name"), api_key, "totp", s)
    log.info("kite_login_done", user=d.get("user_name"),
             at=dt.datetime.now(live.IST).isoformat(timespec="seconds"))
    return {"status": "logged_in", "user": d.get("user_name")}

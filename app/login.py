"""The login gate: middleware, the server-rendered form, and the two endpoints.

WHAT IS OPEN AND WHAT IS CLOSED
-------------------------------
Closed: everything. The SPA bundle, every /api route, the assets.
Open: /login, /api/login, /api/logout, and /api/ping.

/api/ping exists so a monitor can tell "the process is up" from "the process is
down" without a credential. It returns a literal {"ok": true} and NOTHING else --
no scan dates, no symbol counts, no config. /api/health stays behind the gate
precisely because it leaks freshness and universe sizes.

Gating the ASSETS matters as much as gating the API. If the bundle were public,
anyone on the subnet could read the data shapes, the endpoint list and the column
names without logging in, which is most of what a scanner reveals about a strategy.
"""

from __future__ import annotations

import html
import time

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware

from . import auth
from .config import get_settings

router = APIRouter()

# Paths reachable without a session.
OPEN_PATHS = {"/login", "/api/login", "/api/logout", "/api/ping", "/favicon.ico"}


def _client_ip(request: Request) -> str:
    """The address the lockout counts against.

    Behind a reverse proxy every request arrives from the PROXY's address, so
    client.host is identical for every user. Counting failures against that shared
    value means one person's eight fat-fingered attempts lock everybody else out --
    a self-inflicted outage, and a trivial denial-of-service from outside.

    So when a proxy is trusted we take the first entry of X-Forwarded-For, the
    conventional position for the originating client.

    Stated plainly, because it is a real weakness: that first entry is
    client-supplied, so someone brute-forcing can rotate it to sidestep the lockout.
    That is the accepted trade -- the alternative locks out real users, and the
    fixed delay on every failed attempt still bounds the guessing rate. The lockout
    is rate-limiting, not authorisation; nothing is granted on the strength of this
    value.
    """
    s = get_settings()
    if s.auth_trusted_proxy:
        # CF-Connecting-IP FIRST, and this ordering is load-bearing.
        #
        # Cloudflare does not replace X-Forwarded-For, it APPENDS to it. A client
        # sending "X-Forwarded-For: 1.2.3.4" arrives as "1.2.3.4, <real client>", so
        # the conventional first entry is attacker-controlled: it can be rotated to
        # evade the lockout, or set to a COLLEAGUE's address to lock them out
        # deliberately. Cloudflare overwrites CF-Connecting-IP unconditionally on
        # every proxied request, so it cannot be pre-set by the caller.
        cf = request.headers.get("cf-connecting-ip")
        if cf and cf.strip():
            return cf.strip()

        # Fallback for a non-Cloudflare proxy (Render alone, nginx, Tailscale), where
        # the first-entry convention does hold.
        xff = request.headers.get("x-forwarded-for")
        if xff:
            first = xff.split(",")[0].strip()
            if first:
                return first
    return request.client.host if request.client else "unknown"


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        if path in OPEN_PATHS:
            return await call_next(request)

        # No users configured => the gate is not armed.
        #
        # On LOOPBACK, fail open: a fresh clone must not lock its owner out before
        # they can create the first account.
        #
        # On anything else, fail CLOSED. A public bind with no accounts is not a
        # convenience, it is an open door onto the book value, the position sizes
        # and the pre-execution shortlist -- and it would look completely normal.
        # In a container this happens the moment AUTH_USERS_JSON is missing or
        # malformed, which is exactly when nobody is watching.
        if not auth.auth_configured():
            s = get_settings()
            if s.host in ("127.0.0.1", "localhost", "::1"):
                response = await call_next(request)
                response.headers["X-Auth-Status"] = "not-configured-loopback"
                return response
            return JSONResponse(
                status_code=503,
                content={
                    "detail": (
                        "This deployment has no accounts configured, so the login "
                        "gate is not armed. Refusing to serve on a non-loopback "
                        "bind rather than exposing the dashboard. Set "
                        "AUTH_USERS_JSON (see `momentum users export`)."
                    )
                },
                headers={"X-Auth-Status": "not-configured-refusing"},
            )

        user = auth.read_session(request.cookies.get(auth.COOKIE_NAME))
        if user:
            request.state.user = user
            return await call_next(request)

        # An API caller gets JSON it can act on; a browser gets the form.
        if path.startswith("/api/"):
            return JSONResponse(
                status_code=401,
                content={"detail": "authentication required", "login": "/login"},
            )
        nxt = request.url.path
        if request.url.query:
            nxt += "?" + request.url.query
        return RedirectResponse(url=f"/login?next={nxt}", status_code=303)


# ================================================================== the form
def _page(
    error: str | None = None,
    nxt: str = "/",
    notice: str | None = None,
    forwarded_proto: str | None = None,
) -> str:
    s = get_settings()
    safe_next = html.escape(nxt, quote=True)
    err = f'<div class="msg msg--err">{html.escape(error)}</div>' if error else ""
    note = f'<div class="msg msg--note">{html.escape(notice)}</div>' if notice else ""
    ok, why = auth.transport_is_safe(s, forwarded_proto=forwarded_proto)
    warn = (
        ""
        if ok
        else '<div class="msg msg--warn">' + html.escape(why) + "</div>"
    )
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Momentum Tracker</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;500;700&display=swap" rel="stylesheet">
<style>
  :root {{ --bg:#0B0E14; --card:#12161F; --rule:#242B38; --ink:#E7EBF2;
           --faint:#78839A; --accent:#5B8DFF; --bad:#FF6259; --warn:#E8A93B; }}
  * {{ box-sizing:border-box }}
  body {{ margin:0; min-height:100vh; display:flex; align-items:center;
          justify-content:center; background:var(--bg); color:var(--ink);
          font-family:'Montserrat',system-ui,sans-serif; font-size:13px }}
  .box {{ width:100%; max-width:360px; padding:32px;
          background:var(--card); border:1px solid var(--rule); border-radius:12px }}
  .brand {{ display:flex; align-items:center; gap:10px; margin-bottom:4px }}
  .mark {{ width:22px; height:22px; border-radius:5px;
           background:linear-gradient(135deg,var(--accent),#9DBBFF) }}
  h1 {{ margin:0; font-size:20px; font-weight:700; letter-spacing:.01em }}
  .sub {{ color:var(--faint); font-size:11px; text-transform:uppercase;
          letter-spacing:.08em; margin:0 0 24px 32px }}
  label {{ display:block; font-size:11px; text-transform:uppercase;
           letter-spacing:.06em; color:var(--faint); margin:14px 0 5px }}
  input {{ width:100%; padding:10px 12px; border-radius:7px; font-size:13px;
           font-family:inherit; color:var(--ink);
           background:#0E131B; border:1px solid var(--rule) }}
  input:focus {{ outline:none; border-color:var(--accent) }}
  button {{ width:100%; margin-top:22px; padding:11px; border:0; border-radius:7px;
            background:var(--accent); color:#0B0E14; font-family:inherit;
            font-size:13px; font-weight:700; cursor:pointer }}
  button:hover {{ filter:brightness(1.08) }}
  .msg {{ margin-top:16px; padding:9px 11px; border-radius:7px; font-size:11px;
          line-height:1.5 }}
  .msg--err {{ background:rgba(255,98,89,.12); border:1px solid rgba(255,98,89,.35);
               color:var(--bad) }}
  .msg--warn {{ background:rgba(232,169,59,.10); border:1px solid rgba(232,169,59,.32);
                color:var(--warn) }}
  .msg--note {{ background:rgba(91,141,255,.10); border:1px solid rgba(91,141,255,.3);
                color:var(--accent) }}
  .foot {{ margin-top:20px; color:var(--faint); font-size:11px; line-height:1.6 }}
</style></head><body>
<form class="box" method="post" action="/api/login" autocomplete="on">
  <div class="brand"><span class="mark"></span><h1>Momentum Tracker</h1></div>
  <p class="sub">NSE &middot; corporate-action adjusted</p>
  <input type="hidden" name="next" value="{safe_next}">
  <label for="user_id">User ID</label>
  <input id="user_id" name="user_id" autocomplete="username" required autofocus>
  <label for="password">Password</label>
  <input id="password" name="password" type="password" autocomplete="current-password" required>
  <button type="submit">Sign in</button>
  {err}{note}{warn}
  <div class="foot">
    Serving <strong>{html.escape(s.host)}:{s.port}</strong>.
    Sessions last {s.auth_session_hours}h.
  </div>
</form></body></html>"""


@router.get("/login", include_in_schema=False)
def login_page(request: Request) -> HTMLResponse:
    nxt = request.query_params.get("next") or "/"
    # Only same-site relative targets: an absolute URL here would turn the login
    # into an open redirect that could bounce a signed-in user off-site.
    if not nxt.startswith("/") or nxt.startswith("//"):
        nxt = "/"
    notice = None
    if not auth.auth_configured():
        notice = (
            "No accounts exist yet, so the dashboard is currently OPEN. "
            "Run: momentum users add <id>"
        )
    return HTMLResponse(
        _page(
            nxt=nxt,
            notice=notice,
            forwarded_proto=request.headers.get("x-forwarded-proto"),
        )
    )


@router.post("/api/login", include_in_schema=False)
def do_login(
    request: Request,
    user_id: str = Form(...),
    password: str = Form(...),
    next: str = Form("/"),
):
    s = get_settings()
    ip = _client_ip(request)

    fwd = request.headers.get("x-forwarded-proto")
    ok, why = auth.transport_is_safe(s, forwarded_proto=fwd)
    if not ok:
        return HTMLResponse(
            _page(error=why, nxt=next, forwarded_proto=fwd), status_code=403
        )

    locked, wait = auth.is_locked_out(ip, s)
    if locked:
        return HTMLResponse(
            _page(error=f"Too many failed attempts. Try again in {wait}s.", nxt=next,
                  forwarded_proto=fwd),
            status_code=429,
        )

    user = auth.get_user(user_id)
    # Verify against a dummy hash when the user does not exist, so a wrong ID and a
    # wrong password take the same time. Otherwise the response latency tells an
    # attacker which IDs are real.
    stored = user.password_hash if user else auth.hash_password("__no_such_user__")
    valid = auth.verify_password(password, stored) and user is not None

    if not valid:
        auth.record_failure(ip, s)
        time.sleep(0.4)   # blunt the request rate regardless of the counter
        return HTMLResponse(
            _page(error="Incorrect user ID or password.", nxt=next, forwarded_proto=fwd),
            status_code=401,
        )

    auth.clear_failures(ip)
    token, max_age = auth.issue_session(user.user_id, s)
    target = next if next.startswith("/") and not next.startswith("//") else "/"
    resp = RedirectResponse(url=target, status_code=303)
    resp.set_cookie(
        auth.COOKIE_NAME, token,
        max_age=max_age, httponly=True, samesite="lax",
        # Secure only under TLS: setting it on plain HTTP makes the browser drop the
        # cookie and the login silently fails to stick.
        secure=bool(s.auth_cookie_secure),
        path="/",
    )
    return resp


@router.get("/api/logout", include_in_schema=False)
@router.post("/api/logout", include_in_schema=False)
def do_logout() -> RedirectResponse:
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(auth.COOKIE_NAME, path="/")
    return resp


@router.get("/api/ping", include_in_schema=False)
def ping() -> dict:
    """Unauthenticated liveness only. Deliberately reveals nothing else."""
    return {"ok": True}


@router.get("/api/whoami")
def whoami(request: Request) -> dict:
    user_id = getattr(request.state, "user", None)
    u = auth.get_user(user_id) if user_id else None
    return {
        "authenticated": u is not None,
        "user_id": u.user_id if u else None,
        "name": u.name if u else None,
        "role": u.role if u else None,
        "auth_configured": auth.auth_configured(),
    }

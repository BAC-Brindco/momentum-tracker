"""Login gate for the dashboard. Session cookies, scrypt-hashed passwords.

THREAT MODEL, STATED SO THE DESIGN CAN BE JUDGED
-----------------------------------------------
This protects an unauthenticated dashboard that serves a book value, position sizes
and a pre-execution shortlist, currently bound to 0.0.0.0 on a corporate subnet. The
attacker it defends against is somebody on that subnet who finds the port. It is NOT
hardened against an attacker who can read this machine's disk, or who can capture
traffic on the wire.

WHAT IT DOES NOT PROTECT AGAINST, AND WHY THAT MATTERS
-----------------------------------------------------
The server speaks plain HTTP. A password submitted over the LAN crosses the wire in
the clear and is readable by anyone able to capture packets on that segment. On
localhost that is irrelevant; over a shared subnet it is a real limitation, and the
cookie is equally interceptable. The honest fix is TLS (or Tailscale, which
encrypts the transport for you) -- not a cleverer cookie. `AUTH_INSECURE_TRANSPORT`
must be explicitly set to run this over a non-loopback bind, so nobody does it by
accident.

PASSWORD STORAGE
----------------
scrypt from the standard library: n=2^14, r=8, p=1, with a 16-byte random salt per
user. No new dependency, and a KDF rather than a bare hash so a leaked file is not
trivially reversible. Plaintext is never written anywhere -- not to the users file,
not to a log, not to the process table.

SESSIONS
--------
A signed cookie: base64(user|issued|expires) + "." + HMAC-SHA256. Stateless, so it
survives the nightly server restart, but every request re-checks that the user still
EXISTS in the users file -- which is what makes removing a user take effect
immediately rather than at token expiry.

WHY THE LOGIN PAGE IS SERVER-RENDERED
-------------------------------------
An unauthenticated visitor gets a plain HTML form and nothing else: no bundle, no
API, no data shapes. If login were a route inside the SPA, the whole application
would have to be served before anyone proved who they were.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT, Settings, get_settings

# scrypt cost. n=2^14 is ~100ms per hash on this class of machine: slow enough to
# make offline guessing expensive, fast enough that a login does not feel broken.
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
KEY_BYTES = 32

COOKIE_NAME = "mt_session"
USERS_FILE = PROJECT_ROOT / "auth_users.json"      # gitignored
SECRET_FILE = PROJECT_ROOT / ".auth_secret"        # gitignored


# ============================================================ password hashing
def hash_password(password: str) -> str:
    """scrypt hash as `scrypt$n$r$p$salt_b64$key_b64`. Self-describing on purpose:
    the cost parameters travel with the hash, so they can be raised later without
    invalidating existing users."""
    if not password:
        raise ValueError("empty password")
    salt = secrets.token_bytes(SALT_BYTES)
    key = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P,
        dklen=KEY_BYTES,
    )
    return "scrypt${}${}${}${}${}".format(
        SCRYPT_N, SCRYPT_R, SCRYPT_P,
        base64.b64encode(salt).decode(), base64.b64encode(key).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    """Constant-time verify. Returns False on any malformed record rather than
    raising, so a corrupt users file cannot become an authentication bypass."""
    try:
        scheme, n, r, p, salt_b64, key_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        key = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt_b64),
            n=int(n), r=int(r), p=int(p),
            dklen=len(base64.b64decode(key_b64)),
        )
        return hmac.compare_digest(key, base64.b64decode(key_b64))
    except Exception:  # noqa: BLE001
        return False


# ================================================================= users store
@dataclass(frozen=True)
class User:
    user_id: str
    name: str
    role: str
    password_hash: str


def _load_raw() -> dict[str, Any]:
    """Accounts, from the file if there is one, otherwise from the environment.

    The file wins when both exist, so a workstation is never silently overridden by
    a stale variable left in a shell.

    AUTH_USERS_JSON exists because a container has no persistent disk: the image is
    rebuilt from the repo (which cannot contain the hashes) and the filesystem is
    reset on every deploy. It holds the same JSON the file does -- scrypt hashes,
    never plaintext -- and `momentum users export` emits it ready to paste.

    A malformed value is treated as NO ACCOUNTS rather than raising, which combined
    with the public-bind guard in login.py means a typo'd variable takes the site
    down loudly instead of opening it quietly. That is the safer direction to fail.
    """
    if USERS_FILE.exists():
        try:
            return json.loads(USERS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"users": []}

    env = os.environ.get("AUTH_USERS_JSON")
    if env:
        try:
            raw = json.loads(env)
            if isinstance(raw, dict) and isinstance(raw.get("users"), list):
                return raw
        except ValueError:
            pass
    return {"users": []}


def list_users() -> list[User]:
    return [
        User(
            user_id=str(u.get("id", "")).strip().lower(),
            name=u.get("name") or u.get("id", ""),
            role=u.get("role", "admin"),
            password_hash=u.get("password_hash", ""),
        )
        for u in _load_raw().get("users", [])
        if u.get("id") and u.get("password_hash")
    ]


def get_user(user_id: str) -> User | None:
    uid = (user_id or "").strip().lower()
    return next((u for u in list_users() if u.user_id == uid), None)


def save_users(users: list[dict[str, Any]]) -> None:
    """Write the users file with 0600-ish intent. Contains hashes only."""
    payload = {
        "_comment": (
            "Password HASHES only -- scrypt, never plaintext. This file is "
            "gitignored and must stay that way. Manage it with `momentum users`."
        ),
        "users": users,
    }
    USERS_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.chmod(USERS_FILE, 0o600)
    except OSError:
        # Windows ignores POSIX modes; NTFS ACLs are the real control there.
        pass


def upsert_user(user_id: str, password: str, name: str | None = None,
                role: str = "admin") -> None:
    uid = user_id.strip().lower()
    if not uid:
        raise ValueError("empty user id")
    users = [
        {"id": u.user_id, "name": u.name, "role": u.role, "password_hash": u.password_hash}
        for u in list_users()
        if u.user_id != uid
    ]
    users.append(
        {
            "id": uid,
            "name": name or user_id,
            "role": role,
            "password_hash": hash_password(password),
        }
    )
    users.sort(key=lambda u: u["id"])
    save_users(users)


def remove_user(user_id: str) -> bool:
    uid = user_id.strip().lower()
    before = list_users()
    kept = [
        {"id": u.user_id, "name": u.name, "role": u.role, "password_hash": u.password_hash}
        for u in before
        if u.user_id != uid
    ]
    if len(kept) == len(before):
        return False
    save_users(kept)
    return True


def auth_configured() -> bool:
    return bool(list_users())


# ==================================================================== sessions
def _secret() -> bytes:
    """HMAC key, persisted so sessions survive a restart.

    Generated on first use rather than shipped with a default: a hardcoded fallback
    secret is the same as no signature at all, because anyone with the source could
    mint a valid cookie.
    """
    env = os.environ.get("AUTH_SECRET")
    if env:
        return env.encode("utf-8")
    if SECRET_FILE.exists():
        data = SECRET_FILE.read_bytes().strip()
        if len(data) >= 32:
            return data
    token = secrets.token_bytes(48)
    SECRET_FILE.write_bytes(token)
    try:
        os.chmod(SECRET_FILE, 0o600)
    except OSError:
        pass
    return token


def issue_session(user_id: str, settings: Settings | None = None) -> tuple[str, int]:
    """(cookie value, max_age seconds)."""
    s = settings or get_settings()
    now = int(time.time())
    exp = now + s.auth_session_hours * 3600
    payload = f"{user_id}|{now}|{exp}".encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}", exp - now


def read_session(cookie: str | None) -> str | None:
    """The user id a valid cookie names, or None.

    Checks the signature FIRST, then expiry, then that the user still exists. That
    last check is what makes `users remove` effective immediately.
    """
    if not cookie or "." not in cookie:
        return None
    body, _, sig = cookie.rpartition(".")
    expected = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        pad = "=" * (-len(body) % 4)
        user_id, _issued, exp = base64.urlsafe_b64decode(body + pad).decode().split("|")
        if int(exp) < int(time.time()):
            return None
    except Exception:  # noqa: BLE001
        return None
    return user_id if get_user(user_id) else None


# ============================================================== rate limiting
# Per-IP failure counter. In-memory on purpose: this is a single-process app on one
# machine, and a restart clearing the counters is an acceptable trade against
# carrying a dependency or a table for it.
_failures: dict[str, list[float]] = {}


def record_failure(ip: str, settings: Settings | None = None) -> None:
    s = settings or get_settings()
    window = s.auth_lockout_minutes * 60
    now = time.time()
    hits = [t for t in _failures.get(ip, []) if now - t < window]
    hits.append(now)
    _failures[ip] = hits


def is_locked_out(ip: str, settings: Settings | None = None) -> tuple[bool, int]:
    """(locked, seconds remaining)."""
    s = settings or get_settings()
    window = s.auth_lockout_minutes * 60
    now = time.time()
    hits = [t for t in _failures.get(ip, []) if now - t < window]
    _failures[ip] = hits
    if len(hits) < s.auth_max_attempts:
        return False, 0
    return True, int(window - (now - min(hits))) + 1


def clear_failures(ip: str) -> None:
    _failures.pop(ip, None)


# =============================================================== transport check
def transport_is_safe(
    settings: Settings | None = None, *, forwarded_proto: str | None = None
) -> tuple[bool, str]:
    """Is it acceptable to accept a password over this connection?

    Loopback is fine: the traffic never leaves the machine. A non-loopback bind over
    plain HTTP puts the password on the wire in cleartext, so it is refused unless
    something explicitly says otherwise.

    `forwarded_proto` is the request's X-Forwarded-Proto header, and it is checked
    PER REQUEST rather than once at startup. A managed host terminates TLS at its
    edge and forwards plain HTTP to the container, so the socket looks insecure while
    the browser's connection was in fact encrypted -- the header is the only evidence
    available, and it is only evidence at all when a proxy is known to be in front.

    Callers with no request in hand (the `users check` CLI) pass None, which reports
    the CONFIGURED posture rather than asserting a specific request was safe.
    """
    s = settings or get_settings()
    if s.host in ("127.0.0.1", "localhost", "::1"):
        return True, "loopback"

    if s.auth_trusted_proxy:
        proto = (forwarded_proto or "").lower().split(",")[0].strip()
        if proto == "https":
            return True, "behind a trusted proxy, X-Forwarded-Proto: https"
        if forwarded_proto is None:
            return True, (
                "AUTH_TRUSTED_PROXY is set; each request is checked for "
                "X-Forwarded-Proto: https"
            )
        # A proxy is configured but this request did not come through TLS. Usually
        # someone reaching the container directly, bypassing the edge.
        return False, (
            f"AUTH_TRUSTED_PROXY is set but this request arrived with "
            f"X-Forwarded-Proto: {proto or '(absent)'}, not https. Reach the site "
            "through its HTTPS address rather than the container directly."
        )

    if s.auth_insecure_transport:
        return True, "non-loopback, explicitly allowed (password crosses the wire in cleartext)"
    return False, (
        f"HOST is {s.host} and the server speaks plain HTTP, so a password would "
        "cross the network in cleartext. Either set HOST=127.0.0.1, put TLS or "
        "Tailscale in front (then set AUTH_TRUSTED_PROXY=true), or set "
        "AUTH_INSECURE_TRANSPORT=true to accept the risk."
    )

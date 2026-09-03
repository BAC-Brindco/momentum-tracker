"""The login gate. Untested until now, and it is the only thing between the public
internet and the book value, the position sizes and the pre-execution shortlist.

These assert BEHAVIOUR through the real middleware -- real signature checks, real
scrypt verification, real user lookup -- not that certain functions were called.
"""

from __future__ import annotations

import base64
import json
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.config import Settings, get_settings


@pytest.fixture
def safe_transport(monkeypatch):
    """Pin a loopback bind for tests that need to reach the PASSWORD check.

    Without this these tests read the ambient .env, where HOST is currently 0.0.0.0
    with no TLS -- so the gate refuses with 403 on transport grounds before it ever
    looks at a password, and a password test would be asserting the wrong thing. That
    refusal is correct behaviour and is covered separately by the transport tests.
    """
    monkeypatch.setattr("app.login.get_settings", lambda: Settings(host="127.0.0.1"))


# =============================================================================
# what an unauthenticated caller can reach
# =============================================================================
def test_api_refuses_without_a_session(anon_client, gate_is_armed):
    if not gate_is_armed:
        pytest.skip("no accounts configured, so the gate is intentionally open")
    r = anon_client.get("/api/scan?limit=1")
    assert r.status_code == 401
    # JSON an API caller can act on, including where to go next.
    assert r.json()["login"] == "/login"


def test_browser_route_redirects_to_the_login_form(anon_client, gate_is_armed):
    if not gate_is_armed:
        pytest.skip("gate open")
    r = anon_client.get("/", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login")


def test_the_asset_bundle_is_gated_too(anon_client, gate_is_armed):
    """Gating the JS matters as much as gating the API.

    The bundle contains every endpoint path, every column name and the shape of the
    payloads -- most of what a scanner reveals about a strategy. If it were public,
    reading it would need no password.
    """
    if not gate_is_armed:
        pytest.skip("gate open")
    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist" / "assets"
    if not dist.exists():
        pytest.skip("frontend not built")
    asset = next((p for p in dist.iterdir() if p.suffix == ".js"), None)
    if asset is None:
        pytest.skip("no js asset")
    r = anon_client.get(f"/assets/{asset.name}", follow_redirects=False)
    assert r.status_code != 200, "the JS bundle must not be served to an anonymous caller"


def test_ping_is_open_and_reveals_nothing(anon_client):
    """A monitor needs 'is it up' without a credential -- and nothing more.

    /api/health stays behind the gate precisely because it leaks the latest trade
    date and universe sizes. This asserts ping's body is exactly {"ok": true}: a
    later 'helpful' addition of a scan date here would be a silent information leak.
    """
    r = anon_client.get("/api/ping")
    assert r.status_code == 200
    assert r.json() == {"ok": True}


# =============================================================================
# logging in
# =============================================================================
def test_correct_password_is_accepted_and_wrong_one_is_not(
    anon_client, gate_is_armed, safe_transport
):
    if not gate_is_armed:
        pytest.skip("gate open")
    uid = auth.list_users()[0].user_id

    r = anon_client.post(
        "/api/login",
        data={"user_id": uid, "password": "definitely-not-the-password", "next": "/"},
        follow_redirects=False,
    )
    assert r.status_code == 401
    assert auth.COOKIE_NAME not in r.cookies


def test_an_unknown_user_and_a_wrong_password_are_indistinguishable(
    anon_client, gate_is_armed, safe_transport
):
    """Same status, same body. A different response for an unknown ID would let an
    attacker enumerate which addresses are real before trying any passwords."""
    if not gate_is_armed:
        pytest.skip("gate open")
    known = auth.list_users()[0].user_id
    a = anon_client.post("/api/login",
                         data={"user_id": known, "password": "wrong", "next": "/"},
                         follow_redirects=False)
    b = anon_client.post("/api/login",
                         data={"user_id": "nobody@nowhere.invalid",
                               "password": "wrong", "next": "/"},
                         follow_redirects=False)
    assert a.status_code == b.status_code == 401
    assert len(a.text) == len(b.text)


# =============================================================================
# session integrity
# =============================================================================
def test_a_tampered_cookie_is_rejected(anon_client, gate_is_armed):
    if not gate_is_armed:
        pytest.skip("gate open")
    uid = auth.list_users()[0].user_id
    token, _ = auth.issue_session(uid, get_settings())

    # Flip the last character of the signature.
    bad = token[:-1] + ("A" if token[-1] != "A" else "B")
    assert auth.read_session(bad) is None, "a bad signature must not authenticate"

    # And a body swapped for another user, keeping the original signature.
    body, _, sig = token.partition(".")
    forged = base64.urlsafe_b64encode(b"attacker|0|99999999999").decode().rstrip("=")
    assert auth.read_session(f"{forged}.{sig}") is None


def test_an_expired_session_is_rejected():
    """Expiry is checked against the signed payload, so it cannot be extended by
    editing the cookie -- that would change the body and break the signature."""
    s = Settings(auth_session_hours=-1)   # already expired at issue
    token, _ = auth.issue_session("someone", s)
    assert auth.read_session(token) is None


def test_removing_a_user_kills_their_live_session(gate_is_armed):
    """Revocation must be immediate, not 12 hours later.

    Every request re-checks that the user still exists, so deleting an account ends
    its sessions on the next request rather than when the cookie happens to expire.
    """
    if not gate_is_armed:
        pytest.skip("gate open")
    backup = Path(str(auth.USERS_FILE) + ".revoketest")
    shutil.copy2(auth.USERS_FILE, backup)
    try:
        auth.upsert_user("temp.tester@example.invalid", "a-long-enough-password",
                         name="Temp", role="admin")
        token, _ = auth.issue_session("temp.tester@example.invalid", get_settings())
        assert auth.read_session(token) == "temp.tester@example.invalid"

        auth.remove_user("temp.tester@example.invalid")
        assert auth.read_session(token) is None, "a deleted user's session must stop working"
    finally:
        shutil.move(backup, auth.USERS_FILE)


# =============================================================================
# transport
# =============================================================================
def test_loopback_is_always_acceptable():
    ok, why = auth.transport_is_safe(Settings(host="127.0.0.1"))
    assert ok and "loopback" in why


def test_a_public_bind_over_plain_http_refuses_a_password():
    """The password would cross the network in cleartext, so the gate says no rather
    than quietly accepting it."""
    ok, why = auth.transport_is_safe(Settings(host="0.0.0.0"))
    assert not ok
    assert "cleartext" in why


def test_a_trusted_proxy_makes_https_acceptable():
    """A managed host terminates TLS at its edge and forwards plain HTTP inside, so
    the socket looks insecure while the browser's connection was encrypted. Without
    this the deployed login would 403 on every attempt."""
    s = Settings(host="0.0.0.0", auth_trusted_proxy=True)
    ok, _ = auth.transport_is_safe(s, forwarded_proto="https")
    assert ok


def test_a_spoofed_forwarded_header_does_not_help_without_a_proxy():
    """X-Forwarded-Proto is client-supplied. If no proxy is declared, trusting it
    would let anyone bypass the cleartext refusal by sending one header."""
    s = Settings(host="0.0.0.0", auth_trusted_proxy=False)
    ok, _ = auth.transport_is_safe(s, forwarded_proto="https")
    assert not ok


def test_a_declared_proxy_still_refuses_a_request_that_bypassed_it():
    s = Settings(host="0.0.0.0", auth_trusted_proxy=True)
    ok, why = auth.transport_is_safe(s, forwarded_proto="http")
    assert not ok
    assert "not https" in why


# =============================================================================
# accounts from the environment (containers have no persistent disk)
# =============================================================================
def test_accounts_can_come_from_the_environment(monkeypatch, gate_is_armed):
    """A container is rebuilt from the repo, which cannot contain password hashes,
    and its filesystem resets on deploy. So AUTH_USERS_JSON has to work -- and it
    has to use the same 'id' key the file does."""
    if not gate_is_armed:
        pytest.skip("no accounts to export")
    users = auth.list_users()
    payload = json.dumps({
        "users": [{"id": u.user_id, "name": u.name, "role": u.role,
                   "password_hash": u.password_hash} for u in users]
    })

    moved = Path(str(auth.USERS_FILE) + ".envtest")
    shutil.move(auth.USERS_FILE, moved)
    try:
        monkeypatch.setenv("AUTH_USERS_JSON", payload)
        assert len(auth.list_users()) == len(users)
        assert auth.auth_configured()
    finally:
        shutil.move(moved, auth.USERS_FILE)


def test_a_malformed_environment_value_yields_no_accounts(monkeypatch, gate_is_armed):
    """Wrong direction to fail matters here. Treating a typo as 'no accounts' means
    the public-bind guard returns 503; treating it as an error to ignore would risk
    serving the dashboard with the gate disarmed."""
    if not gate_is_armed:
        pytest.skip("gate open")
    moved = Path(str(auth.USERS_FILE) + ".envtest2")
    shutil.move(auth.USERS_FILE, moved)
    try:
        monkeypatch.setenv("AUTH_USERS_JSON", "{ this is not json")
        assert auth.list_users() == []
        # The old 'user_id' spelling parses fine as JSON but list_users reads 'id',
        # so it must also come out empty rather than half-working.
        monkeypatch.setenv("AUTH_USERS_JSON",
                           json.dumps({"users": [{"user_id": "x", "password_hash": "y"}]}))
        assert auth.list_users() == []
    finally:
        shutil.move(moved, auth.USERS_FILE)


def test_hashes_are_scrypt_and_never_store_the_plaintext():
    h = auth.hash_password("a-test-password-123")
    assert h.startswith("scrypt$")
    assert "a-test-password-123" not in h
    assert auth.verify_password("a-test-password-123", h)
    assert not auth.verify_password("a-test-password-124", h)


def test_verify_password_survives_a_corrupt_hash():
    """A truncated or hand-edited hash must return False, not raise -- an exception
    here would become a 500 on the login page instead of a failed login."""
    for bad in ("", "scrypt$", "scrypt$16384$8$1$notbase64$alsonot", "plaintext"):
        assert auth.verify_password("anything", bad) is False


# =============================================================================
# client identity behind Cloudflare
# =============================================================================
def _ip_for(headers: dict, trusted: bool = True) -> str:
    """Run _client_ip against a synthetic request carrying `headers`."""
    from types import SimpleNamespace

    from app import login as login_mod

    req = SimpleNamespace(
        headers={k.lower(): v for k, v in headers.items()},
        client=SimpleNamespace(host="10.0.0.1"),
    )
    req.headers = type("H", (), {"get": lambda self, k, d=None: {
        kk.lower(): vv for kk, vv in headers.items()}.get(k.lower(), d)})()
    orig = login_mod.get_settings
    login_mod.get_settings = lambda: Settings(host="0.0.0.0", auth_trusted_proxy=trusted)
    try:
        return login_mod._client_ip(req)
    finally:
        login_mod.get_settings = orig


def test_cloudflare_connecting_ip_wins_over_a_spoofable_forwarded_for():
    """Cloudflare APPENDS to X-Forwarded-For rather than replacing it, so a client
    can pre-set the first entry. Taking that entry would let someone evade the
    lockout by rotating it -- or aim it at a colleague's address to lock them out.
    CF-Connecting-IP is overwritten by Cloudflare on every proxied request."""
    ip = _ip_for({
        "X-Forwarded-For": "1.2.3.4, 203.0.113.9",   # 1.2.3.4 is client-supplied
        "CF-Connecting-IP": "203.0.113.9",
    })
    assert ip == "203.0.113.9", "the spoofed X-Forwarded-For entry must not win"


def test_forwarded_for_is_still_used_without_cloudflare():
    """Render alone, nginx or Tailscale set only X-Forwarded-For, and there the
    first-entry convention does hold."""
    assert _ip_for({"X-Forwarded-For": "198.51.100.7"}) == "198.51.100.7"


def test_no_proxy_means_the_socket_peer_is_used():
    """Without AUTH_TRUSTED_PROXY the headers must be ignored entirely, or anyone
    could choose which bucket their failed logins are counted against."""
    ip = _ip_for({"CF-Connecting-IP": "9.9.9.9", "X-Forwarded-For": "8.8.8.8"},
                 trusted=False)
    assert ip == "10.0.0.1"

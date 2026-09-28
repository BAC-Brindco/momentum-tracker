"""Automated Kite login: TOTP correctness, key/token pairing, the redirect flow.

No network: the Kite endpoints are faked. What must hold:
  * the TOTP matches RFC 6238's published vectors (a wrong code locks nobody out, but
    a subtly wrong one fails every morning)
  * a token is only ever sent with the API key of the app that issued it -- the
    tracker's app and the Strategy_3 live-test app are separate
  * the request_token is read off the redirect, and a one-time Authorise page is
    reported as such rather than as a mystery failure
"""

from __future__ import annotations

import base64
import datetime as dt
import io
import json
import urllib.error

import pytest

from app.config import Settings
from momentum import kite_auth, live

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()


@pytest.mark.parametrize("t,code", [
    (59, "287082"), (1111111109, "081804"), (1111111111, "050471"),
    (1234567890, "005924"), (2000000000, "279037"),
])
def test_totp_matches_rfc6238_vectors(t, code):
    assert kite_auth.totp(RFC_SECRET, at=t) == code


def test_totp_tolerates_spaces_and_lowercase():
    spaced = " ".join(RFC_SECRET[i:i + 4] for i in range(0, len(RFC_SECRET), 4)).lower()
    assert kite_auth.totp(spaced, at=59) == "287082"


def _row(key="TRACKERKEY", tok="TRACKERTOK", hours_ago=1):
    return {"access_token": tok, "api_key": key, "user_name": "U",
            "saved_at": dt.datetime.now(live.IST) - dt.timedelta(hours=hours_ago)}


def test_stored_session_is_used_with_its_own_key(monkeypatch, tmp_path):
    monkeypatch.setattr(live, "stored_session", lambda s: _row())
    monkeypatch.setattr(live, "_env_or_registry", lambda n: "LIVETESTKEY")
    key, tok, src = live.credentials(Settings(kite_token_file=str(tmp_path / "x.json"), kite_api_key=None))
    assert (key, tok) == ("TRACKERKEY", "TRACKERTOK") and src.startswith("database")


def test_a_local_token_is_paired_with_the_local_key_never_the_db_key(monkeypatch, tmp_path):
    f = tmp_path / "tok.json"
    f.write_text(json.dumps({"access_token": "LIVETESTTOK",
                             "saved_ist": dt.datetime.now(live.IST).isoformat()}))
    # stale cloud row: must not lend its key to the local token
    monkeypatch.setattr(live, "stored_session", lambda s: _row(hours_ago=48))
    monkeypatch.setattr(live, "_env_or_registry", lambda n: "LIVETESTKEY")
    monkeypatch.setattr(live, "LOCAL_TOKEN", tmp_path / "none.json")
    key, tok, _ = live.credentials(Settings(kite_token_file=str(f), kite_api_key=None))
    assert (key, tok) == ("LIVETESTKEY", "LIVETESTTOK")


class _Resp:
    def __init__(self, body=b"{}", headers=None):
        self._b, self.headers = body, headers or {}

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_opener(redirects, final_page=False):
    calls = []

    class Op:
        def open(self, req, timeout=None):
            url = req.full_url
            calls.append(url)
            if "/connect/login" in url and len(calls) == 1:
                raise urllib.error.HTTPError(url, 302, "Found", {"Location": "/"}, io.BytesIO())
            if url.endswith("/api/login"):
                return _Resp(json.dumps({"data": {"request_id": "RID"}}).encode())
            if url.endswith("/api/twofa"):
                assert b"twofa_value=" in req.data
                return _Resp(b'{"status":"success"}')
            hop = len([c for c in calls if "/api/" not in c]) - 2
            if final_page and hop >= len(redirects):
                return _Resp(b"<html>Authorize</html>", {})
            loc = redirects[min(hop, len(redirects) - 1)]
            raise urllib.error.HTTPError(url, 302, "Found", {"Location": loc}, io.BytesIO())

    return Op(), calls


def test_request_token_is_read_off_the_redirect(monkeypatch):
    op, calls = _fake_opener([
        "/connect/login?api_key=K&sess_id=abc",
        "/connect/finish?sess_id=abc",
        "https://127.0.0.1/cb?action=login&type=login&status=success&request_token=RT123",
    ])
    monkeypatch.setattr(kite_auth.urllib.request, "build_opener", lambda *a: op)
    assert kite_auth.request_token("U", "P", RFC_SECRET, "K") == "RT123"
    # the app's redirect URL itself is never fetched
    assert not any("127.0.0.1" in c for c in calls)


def test_the_one_time_authorise_page_is_named(monkeypatch):
    op, _ = _fake_opener(["/connect/authorize?sess_id=abc"], final_page=True)
    monkeypatch.setattr(kite_auth.urllib.request, "build_opener", lambda *a: op)
    with pytest.raises(live.KiteError, match="Authorise"):
        kite_auth.request_token("U", "P", RFC_SECRET, "K")


def test_login_names_every_missing_secret(monkeypatch):
    for n in ("KITE_API_KEY", "KITE_API_SECRET", "KITE_USER_ID", "KITE_PASSWORD", "KITE_TOTP_SECRET"):
        monkeypatch.delenv(n, raising=False)
    with pytest.raises(live.KiteError) as e:
        kite_auth.login(Settings())
    for n in ("KITE_USER_ID", "KITE_PASSWORD", "KITE_TOTP_SECRET"):
        assert n in str(e.value)


def test_login_is_a_noop_when_todays_token_for_this_app_still_works(monkeypatch):
    for n, v in {"KITE_API_KEY": "TRACKERKEY", "KITE_API_SECRET": "S", "KITE_USER_ID": "U",
                 "KITE_PASSWORD": "P", "KITE_TOTP_SECRET": RFC_SECRET}.items():
        monkeypatch.setenv(n, v)
    monkeypatch.setattr(live, "stored_session", lambda s: _row())
    monkeypatch.setattr(live, "_kite_get", lambda *a: {"user_name": "U"})
    monkeypatch.setattr(kite_auth, "request_token",
                        lambda *a: (_ for _ in ()).throw(AssertionError("should not log in")))
    assert kite_auth.login(Settings())["status"] == "valid"


def test_a_token_from_the_other_app_forces_a_fresh_login(monkeypatch):
    for n, v in {"KITE_API_KEY": "TRACKERKEY", "KITE_API_SECRET": "S", "KITE_USER_ID": "U",
                 "KITE_PASSWORD": "P", "KITE_TOTP_SECRET": RFC_SECRET}.items():
        monkeypatch.setenv(n, v)
    monkeypatch.setattr(live, "stored_session", lambda s: _row(key="LIVETESTKEY"))
    stored = {}
    monkeypatch.setattr(kite_auth, "request_token", lambda *a: "RT")
    monkeypatch.setattr(live, "_call", lambda *a, **k: {"access_token": "NEW", "user_name": "U"})
    monkeypatch.setattr(live, "store_session",
                        lambda tok, user, key, src, s=None: stored.update(tok=tok, key=key, src=src))
    assert kite_auth.login(Settings())["status"] == "logged_in"
    assert stored == {"tok": "NEW", "key": "TRACKERKEY", "src": "totp"}

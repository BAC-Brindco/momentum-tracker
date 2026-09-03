"""Give the test suite a real session, so the login gate is exercised not bypassed.

THE PROBLEM THIS SOLVES
-----------------------
The gate arms itself by the existence of accounts. The moment three real logins were
created, every API test started receiving 401 -- 31 of them -- because they had been
written when the app was open and none of them authenticates. The suite had been
green only because nobody had signed up yet.

Two ways to fix that. Stubbing out the middleware would make the tests pass while
removing the gate from everything they cover, so a future change that broke
authorisation would still show green. Instead this mints a GENUINE signed session
cookie with the real `issue_session`, so requests traverse the real middleware, the
real signature check and the real user lookup on their way in.

WHY THIS RUNS AT IMPORT TIME AND NOT IN A FIXTURE
-------------------------------------------------
Several test modules build their client at module scope (`client = TestClient(app)`).
pytest imports test modules during COLLECTION, which happens before any fixture runs,
so a fixture -- even session-scoped and autouse -- would patch too late for those
clients. conftest.py is imported before the test modules are, so the patch has to
happen here, at module level. Ugly, but the alternative is rewriting every module's
client construction to be lazy.

WHAT IS DELIBERATELY NOT PATCHED
--------------------------------
`anon_client` returns a client with no cookie, which is how tests/test_auth_gate.py
asserts that unauthenticated callers are actually turned away. If this file made
authentication unavoidable, the gate would be untestable.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.config import get_settings

# The cookie every client is born holding, or None when no accounts exist (a fresh
# clone, or CI with no AUTH_USERS_JSON). None means the app is open and nothing needs
# injecting -- so the suite works in both states rather than requiring one.
_SESSION_TOKEN: str | None = None

_users = auth.list_users()
if _users:
    _SESSION_TOKEN, _ = auth.issue_session(_users[0].user_id, get_settings())

    _orig_init = TestClient.__init__

    def _init_with_session(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        _orig_init(self, *args, **kwargs)
        self.cookies.set(auth.COOKIE_NAME, _SESSION_TOKEN)

    TestClient.__init__ = _init_with_session  # type: ignore[method-assign]


@pytest.fixture
def anon_client() -> TestClient:
    """A client with NO session, for testing that the gate refuses.

    Built through the patched constructor then explicitly emptied, so it stays
    unauthenticated even though every other client is not.
    """
    from app.main import app

    c = TestClient(app)
    c.cookies.clear()
    return c


@pytest.fixture
def gate_is_armed() -> bool:
    """Whether accounts exist. Tests that assert refusal must skip without them."""
    return bool(auth.list_users())

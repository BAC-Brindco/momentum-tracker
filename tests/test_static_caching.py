"""Cache headers on the served frontend, and the build marker.

THE FAILURE THIS PINS
---------------------
Neither index.html nor the hashed assets carried a Cache-Control header -- only ETag
and Last-Modified. That is not "no caching": with no Cache-Control a browser applies
HEURISTIC freshness and may reuse a response for a long time without revalidating.

What that produced was a deploy nobody could see. The person who pushed it had a cold
cache and got the new build; everyone else kept serving the previous index.html from
disk, which names the previous bundle hash, and that bundle was heuristically cached
too -- so the old app kept working flawlessly and gave no hint of being stale. Two
people on one URL, different builds, no error anywhere.

The headers below are therefore load-bearing, and the asymmetry is the whole point:
the tiny document that NAMES the bundle must never be cached, and the big hashed
bundle it names should be cached for a year. Getting these the wrong way round is
silent, so it is asserted rather than trusted.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app.config import build_info
from app.main import DIST, app

client = TestClient(app)

needs_build = pytest.mark.skipif(
    not (DIST / "index.html").exists(),
    reason="frontend not built; nothing static to serve",
)


def _cc(resp) -> str:
    return resp.headers.get("cache-control", "")


# ------------------------------------------------------------------ index.html
@needs_build
def test_index_is_never_stored():
    """The document that names the bundle must be re-fetched on every load."""
    r = client.get("/")
    assert r.status_code == 200
    assert "no-store" in _cc(r), f"index.html Cache-Control was {_cc(r)!r}"


@needs_build
def test_spa_deep_link_is_also_never_stored():
    """/history serves index.html too, so it needs the same header.

    Easy to miss: the deep-link fallback is a different code path from `/`, and a
    colleague who bookmarked /history would otherwise be the one person still pinned
    to the old build.
    """
    r = client.get("/history")
    assert r.status_code == 200
    assert "no-store" in _cc(r), f"SPA fallback Cache-Control was {_cc(r)!r}"


@needs_build
def test_index_carries_no_max_age():
    """A positive max-age on the HTML would reintroduce the whole bug."""
    cc = _cc(r := client.get("/"))
    assert r.status_code == 200
    assert "max-age=0" in cc or "max-age" not in cc, cc


# --------------------------------------------------------------- hashed assets
@pytest.mark.skipif(
    not (DIST / "assets").exists(), reason="no built assets to serve"
)
def test_hashed_assets_are_immutable():
    """Safe only because the filename is a content hash: changed file, changed URL.

    This is what makes no-store on the HTML cheap -- the 440 KB bundle is still
    cached hard, only the 700-byte pointer to it is not.
    """
    assets = sorted((DIST / "assets").glob("*.js"))
    if not assets:
        pytest.skip("no js assets")
    r = client.get(f"/assets/{assets[0].name}")
    assert r.status_code == 200
    cc = _cc(r)
    assert "immutable" in cc, cc
    assert "max-age=31536000" in cc, cc


def test_the_two_policies_are_opposites():
    """Guards against the headers being applied to the wrong surface.

    Swapping them is silent -- an immutable index.html and a no-store bundle both
    render correctly today and fail on the next deploy.
    """
    from app.main import ASSET_CACHE, HTML_CACHE

    assert "no-store" in HTML_CACHE
    assert "immutable" not in HTML_CACHE
    assert "immutable" in ASSET_CACHE
    assert "no-store" not in ASSET_CACHE


# ---------------------------------------------------------------- build marker
def test_health_reports_the_build():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert "build" in r.json()
    assert set(r.json()["build"]) == {"commit", "commit_full", "branch", "service"}


def test_build_is_none_off_render_rather_than_a_fake_value():
    """Absent deploy metadata must read as absent, not as a placeholder commit."""
    saved = {k: os.environ.pop(k, None) for k in
             ("RENDER_GIT_COMMIT", "RENDER_GIT_BRANCH", "RENDER_SERVICE_NAME")}
    try:
        b = build_info()
        assert b["commit"] is None
        assert b["branch"] is None
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def test_commit_is_shortened_for_display_but_kept_in_full():
    """The footer prints 7 chars; the full sha stays available for a git command."""
    os.environ["RENDER_GIT_COMMIT"] = "0123456789abcdef0123456789abcdef01234567"
    try:
        b = build_info()
        assert b["commit"] == "0123456"
        assert b["commit_full"] == "0123456789abcdef0123456789abcdef01234567"
    finally:
        del os.environ["RENDER_GIT_COMMIT"]

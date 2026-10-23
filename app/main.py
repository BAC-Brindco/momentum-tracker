"""FastAPI app: /api plus the built frontend, one process, one port.

SINGLE-PROCESS BY DEFAULT
-------------------------
start.bat runs `vite build` and this server mounts the resulting dist/, so
everything is on http://localhost:8000 with no CORS and no second terminal. dev.bat
runs vite separately on 5173 with a proxy for hot reload; CORS is enabled for that
origin only, and only when the frontend build is absent or DEV_CORS is set.

SPA FALLBACK, BUT NOT FOR /api
------------------------------
/snapshot/<isin> is a client-side route, so any unmatched GET must return index.html
for the router to handle. The catch-all is registered AFTER the API router and
explicitly refuses /api paths -- otherwise a typo'd API URL would return HTML with a
200, and the frontend would try to JSON.parse a web page.
"""

from __future__ import annotations

import logging
from pathlib import Path

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import login as login_mod
from .api.routes import router
from .config import PROJECT_ROOT, get_settings

structlog.configure(
    processors=[
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="%Y-%m-%d %H:%M:%S"),
        structlog.dev.ConsoleRenderer(colors=False),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
)
log = structlog.get_logger(__name__)

DIST = PROJECT_ROOT / "frontend" / "dist"

app = FastAPI(
    title="Momentum Tracker",
    description=(
        "Daily momentum scanner over the nse-eod corporate-action-adjusted gold "
        "panel. Read-only on the pipeline; verified securities only."
    ),
    version="0.1.0",
)

# ORDER MATTERS. The auth middleware must wrap everything, and the login routes
# must be registered so its OPEN_PATHS can actually resolve. Starlette runs
# middleware outermost-first, so adding this last means it sees every request --
# including the static mount and the SPA fallback.
app.include_router(login_mod.router)
app.include_router(router)
app.add_middleware(login_mod.AuthMiddleware)
# Compress JSON and assets over 1 KB. Nothing in front of Render compresses: the chart
# payloads were going out at ~300 KB and the Factors screen at ~520 KB, which gzip
# cuts to about a quarter. Outermost, so a 401 from the gate is compressed too.
app.add_middleware(GZipMiddleware, minimum_size=1024)

# Dev mode only: vite on 5173 talking to this server on 8000.
if not (DIST / "index.html").exists():
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET"],
        allow_headers=["*"],
    )


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    """Never leak a traceback to the browser; always log it server-side."""
    log.error("unhandled_error", path=str(request.url.path), error=repr(exc))
    return JSONResponse(
        status_code=500,
        content={"detail": f"{type(exc).__name__}: {exc}", "path": request.url.path},
    )


# =============================================================================
# CACHING: index.html MUST REVALIDATE, HASHED ASSETS MUST NOT
# =============================================================================
# Neither response carried a Cache-Control header, only ETag and Last-Modified.
# That is not "no caching" -- with no Cache-Control a browser applies HEURISTIC
# freshness and may reuse a response for a long time WITHOUT revalidating,
# conventionally around 10% of the time since Last-Modified.
#
# For a hashed-asset SPA that is the worst possible default, and it produced a real
# and badly confusing failure: a deploy went out, the person who deployed it saw the
# new build because their cache was cold, and everyone else kept serving last week's
# index.html from disk. That old HTML names the OLD bundle hash, which the new image
# no longer contains -- but the old bundle was heuristically cached too, so the old
# app kept working perfectly and showed no sign of being stale. "Only I can see the
# changes" with no error anywhere is exactly what that looks like.
#
# The fix is the standard split, and the two halves are opposites on purpose:
#
#   index.html      no-store. It is the ~700-byte document that NAMES the current
#                   bundle, so it must be re-fetched on every load. no-store rather
#                   than no-cache because revalidation here is not reliable: this
#                   server answers a conditional request with 200 rather than 304
#                   (verified), so "no-cache" would re-download the file anyway
#                   while still permitting a proxy to hold a copy. no-store is
#                   unambiguous, and 700 bytes per page load is not a cost.
#
#   /assets/*.js    immutable, one year. SAFE because the filename is a hash of the
#   /assets/*.css   contents: a changed file is a changed URL, so a cached entry can
#                   never be wrong. This is what makes the first rule cheap -- the
#                   440 KB bundle is still cached hard, only the pointer to it is not.
#
# Anything served straight from dist by the SPA fallback (favicon, NOTICE) is
# unhashed, so it gets revalidation rather than immutability: correctness over speed
# for files whose names never change.
ASSET_CACHE = "public, max-age=31536000, immutable"
HTML_CACHE = "no-store, must-revalidate"
UNHASHED_CACHE = "no-cache"


class HashedAssets(StaticFiles):
    """StaticFiles that marks its contents immutable.

    Subclassed rather than solved with middleware so the header travels with the
    mount that actually serves hashed files, and cannot be applied to anything else
    by accident.
    """

    def file_response(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = ASSET_CACHE
        return resp


def _html(path: Path) -> FileResponse:
    """index.html, with the header that makes a deploy visible to everyone at once."""
    return FileResponse(path, headers={"Cache-Control": HTML_CACHE})


if (DIST / "assets").exists():
    app.mount("/assets", HashedAssets(directory=DIST / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    idx = DIST / "index.html"
    if not idx.exists():
        raise HTTPException(
            status_code=503,
            detail=(
                "frontend not built. Run `npm --prefix frontend run build` "
                "(or use start.bat), or use dev.bat for the two-process dev mode."
            ),
        )
    return _html(idx)


@app.get("/{full_path:path}", include_in_schema=False)
def spa_fallback(full_path: str) -> FileResponse:
    # An /api path reaching here means no route matched it. Returning index.html
    # would hand the client HTML with a 200 for a broken API call.
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail=f"no such API route: /{full_path}")

    # Serve a real static file if it exists (favicon, vite.svg, NOTICE...).
    candidate = (DIST / full_path).resolve()
    try:
        candidate.relative_to(DIST.resolve())
    except ValueError:
        # Path traversal attempt; refuse rather than falling through to index.html.
        raise HTTPException(status_code=404, detail="not found") from None
    if candidate.is_file():
        # Unhashed (favicon, NOTICE, vite.svg): revalidate rather than cache hard,
        # because the name stays the same when the contents change.
        return FileResponse(candidate, headers={"Cache-Control": UNHASHED_CACHE})

    # A request that LOOKS like a static asset must 404, never fall back to HTML.
    #
    # This is defence in depth against the bug that motivated it: a relative asset
    # base made a deep link request /snapshot/assets/index-*.js, and returning
    # index.html for it meant the browser silently got HTML where it expected
    # JavaScript -- a blank page served with HTTP 200, which is the hardest kind of
    # failure to notice. A 404 here makes any future asset-path mistake obvious.
    tail = full_path.rsplit("/", 1)[-1]
    if full_path.startswith("assets/") or "assets/" in full_path or "." in tail:
        raise HTTPException(status_code=404, detail=f"no such static asset: /{full_path}")

    idx = DIST / "index.html"
    if not idx.exists():
        raise HTTPException(status_code=503, detail="frontend not built")
    return _html(idx)


def serve() -> None:
    """Entry point used by start.bat."""
    import uvicorn

    s = get_settings()
    log.info("serving", host=s.host, port=s.port, dist_present=(DIST / "index.html").exists())
    uvicorn.run("app.main:app", host=s.host, port=s.port, log_level="info")


if __name__ == "__main__":
    serve()

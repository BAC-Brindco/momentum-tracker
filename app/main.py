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


if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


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
    return FileResponse(idx)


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
        return FileResponse(candidate)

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
    return FileResponse(idx)


def serve() -> None:
    """Entry point used by start.bat."""
    import uvicorn

    s = get_settings()
    log.info("serving", host=s.host, port=s.port, dist_present=(DIST / "index.html").exists())
    uvicorn.run("app.main:app", host=s.host, port=s.port, log_level="info")


if __name__ == "__main__":
    serve()

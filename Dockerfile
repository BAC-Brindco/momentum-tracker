# Momentum tracker: one container, FastAPI + the built SPA on one port.
#
# TWO STAGES, AND WHY THE NODE STAGE IS DISCARDED
# -----------------------------------------------
# The frontend is compiled to static files, so Node is a BUILD dependency and not a
# runtime one. Building in a throwaway stage and copying only `dist` keeps Node, npm
# and ~73 MB of node_modules out of the shipped image. On a 512 MB free instance that
# is not housekeeping, it is the difference between starting and being OOM-killed.

# =============================================================================
# stage 1: build the frontend
# =============================================================================
FROM node:22-alpine AS frontend

WORKDIR /build

# package.json and the lockfile FIRST, so Docker's layer cache only invalidates this
# step when dependencies actually change. Copying the whole tree first would reinstall
# every dependency on any source edit -- minutes per deploy, for nothing.
COPY frontend/package.json frontend/package-lock.json ./

# `npm ci` not `npm install`: ci installs exactly the lockfile and fails if
# package.json disagrees with it. A deploy is the wrong place to silently resolve a
# new transitive version -- the whole point is that the cloud build produces the same
# bundle that was tested here.
RUN npm ci

COPY frontend/ ./
RUN npm run build

# =============================================================================
# stage 2: runtime
# =============================================================================
FROM python:3.11-slim-bookworm AS runtime

# PYTHONDONTWRITEBYTECODE: the filesystem is ephemeral, so .pyc files are written
#   once, never reused, and only cost image size.
# PYTHONUNBUFFERED: without it, log lines sit in a pipe buffer and the host's log
#   viewer shows nothing during a slow startup -- which reads as a hung process.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# No build toolchain is installed on purpose. Every dependency here ships a
# manylinux wheel -- polars, and psycopg's [binary] extra which bundles libpq. If a
# future dependency needs compiling, add build-essential in a BUILDER stage and copy
# the wheels across; do not add a compiler to the runtime image.
COPY pyproject.toml ./
RUN pip install --no-cache-dir \
        "fastapi>=0.115" \
        "uvicorn[standard]>=0.32" \
        "polars>=1.17" \
        "numpy>=1.26" \
        "psycopg[binary,pool]>=3.2" \
        "pydantic>=2.9" \
        "pydantic-settings>=2.6" \
        "typer>=0.15" \
        "structlog>=24.4" \
        "openpyxl>=3.1" \
        "python-multipart>=0.0.9"

# Application code. `tests` and `scheduler` are excluded via .dockerignore -- the
# container never runs the scan, so it needs neither.
COPY app/ ./app/
COPY momentum/ ./momentum/
COPY cli.py ./
COPY migrations/ ./migrations/

# The compiled SPA, from stage 1. main.py mounts /assets from here and serves
# index.html for client-side routes.
COPY --from=frontend /build/dist ./frontend/dist

# Non-root. If the process is ever compromised it should not own the filesystem it
# runs on. Nothing here needs write access: accounts arrive via AUTH_USERS_JSON and
# the signing key via AUTH_SECRET, precisely because there is no persistent disk.
RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /app
USER appuser

# 0.0.0.0 because the platform's router has to reach the container. That is also why
# AUTH_TRUSTED_PROXY must be set in the environment: the edge terminates TLS and
# forwards plain HTTP, so the gate needs X-Forwarded-Proto to know the browser's
# connection was in fact encrypted. Without it every login returns 403.
ENV HOST=0.0.0.0 \
    PORT=8000

EXPOSE 8000

# Shell form so ${PORT} expands: managed hosts assign the port at runtime and a
# hardcoded one means the health check never connects and the deploy is marked failed.
#
# One worker, deliberately. Each uvicorn worker is a full Python process with its own
# polars runtime; two would not fit in 512 MB. This serves a handful of requests a
# day from three people -- concurrency is not the constraint, memory is.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]

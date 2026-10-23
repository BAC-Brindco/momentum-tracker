"""Precompute the dashboard's payloads once per scan, instead of once per request.

THE MEASUREMENT THAT JUSTIFIES THIS
-----------------------------------
Serving live against Supabase, a full dashboard load cost 55 seconds. Connection
pooling took it to 20. What remains is per-query round trips -- /api/scan issues ten,
/api/history recomputes every indicator from ~790 bars -- and all of it is waste,
because the answers change exactly ONCE A DAY when the EOD pipeline publishes.

    endpoint            live      cached
    regime               759 ms   one row read
    scan               7,450 ms   one row read
    flows              3,493 ms   one row read
    whats-new          2,844 ms   one row read
    sectors            1,419 ms   one row read
    history (per name) 4,124 ms   one row read

WHY IT CALLS THE ROUTE FUNCTIONS THEMSELVES
-------------------------------------------
build_all() imports the FastAPI route handlers and calls them directly. They are
plain Python functions returning plain dicts, so this reuses the real code path
rather than reimplementing it. A second implementation of the payload shape would
drift from the first, and the drift would be invisible: the cached dashboard and the
live one would disagree with nobody able to say which was right.

The consequence worth stating: whatever the route returns is what gets cached,
including any bug. That is the correct trade. A cache that can differ from the live
answer is worse than no cache.

STALENESS IS CHECKED, NOT ASSUMED
---------------------------------
Every row stores the trade_date it was built for. read() returns nothing when that
does not match the latest successful scan, so the route computes live instead. A
missed cache build therefore degrades to "slow but correct". Serving yesterday's
shortlist as today's is the one outcome worse than being slow.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from typing import Any

import structlog

from app.config import Settings, get_settings
from app.db import connection, fetch_one

log = structlog.get_logger(__name__)

# Routes cached wholesale. /api/health is deliberately absent: it reports whether
# this instance can serve RIGHT NOW, so a cached answer would defeat its only
# purpose. /api/ping likewise touches no database at all.
DASHBOARD_ROUTES = ("regime", "scan", "flows", "sectors", "whats-new")

# build_all() calls the route handlers, and the route handlers call read(). Without
# this the first would recurse into the second and serve yesterday's cache back into
# today's cache -- a cache that refreshes itself from itself and never advances.
# Set for the duration of a build, so a build always computes live.
_BUILDING = False


def _latest_scan_date(settings: Settings | None = None) -> dt.date | None:
    row = fetch_one(
        "SELECT max(trade_date) AS d FROM momentum.scan_run WHERE status = 'success'",
        settings=settings,
    )
    return row["d"] if row else None


# =============================================================================
# read side -- what the routes call
# =============================================================================
def read(route: str, settings: Settings | None = None) -> dict | None:
    """The cached payload for `route`, or None if absent or stale.

    Never raises. A cache is an optimisation; if reading it fails for any reason the
    caller must still be able to compute the answer, so a broken cache costs latency
    and nothing else.
    """
    s = settings or get_settings()
    if not s.cache_enabled or _BUILDING:
        return None
    try:
        # ONE round trip, not two. Looking up the latest scan date separately and
        # then the cache row doubled the network cost of every cached endpoint --
        # which is the entire remaining cost once the payload is precomputed. The
        # freshness comparison happens inside the query instead.
        row = fetch_one(
            """
            SELECT payload, trade_date, built_at
              FROM momentum.api_cache
             WHERE route = %s
               AND trade_date = (SELECT max(trade_date) FROM momentum.scan_run
                                  WHERE status = 'success')
            """,
            (route,),
            settings=s,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("cache_read_failed", route=route, error=repr(exc))
        return None

    if not row:
        return None
    payload = row["payload"]
    if isinstance(payload, str):          # belt and braces across drivers
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        return None
    # Marked so the browser -- and anyone reading a response by hand -- can tell a
    # cached answer from a freshly computed one. An invisible cache is a debugging
    # tax paid later.
    payload = dict(payload)
    payload["_cached"] = {
        "built_at": row["built_at"].isoformat() if row["built_at"] else None,
        "trade_date": row["trade_date"].isoformat() if row["trade_date"] else None,
    }
    return payload


# =============================================================================
# write side -- what the daily job calls
# =============================================================================
def _store(route: str, payload: Any, trade_date: dt.date, build_ms: int,
           settings: Settings | None = None) -> int:
    blob = json.dumps(payload, default=str)
    with connection(settings, writable=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO momentum.api_cache
                   (route, trade_date, payload, bytes, build_ms, built_at)
            VALUES (%s, %s, %s::jsonb, %s, %s, now())
            ON CONFLICT (route) DO UPDATE
               SET trade_date = EXCLUDED.trade_date,
                   payload    = EXCLUDED.payload,
                   bytes      = EXCLUDED.bytes,
                   build_ms   = EXCLUDED.build_ms,
                   built_at   = now()
            """,
            (route, trade_date, blob, len(blob), build_ms),
        )
    return len(blob)


def build_all(settings: Settings | None = None, charts: bool = True) -> dict[str, Any]:
    """Rebuild every cached payload for the latest successful scan."""
    s = settings or get_settings()
    trade_date = _latest_scan_date(s)
    if trade_date is None:
        raise RuntimeError(
            "no successful scan on record, so there is nothing to cache. "
            "Run `momentum recompute-scan` first."
        )

    # Imported here, not at module scope: routes imports the app, and the app imports
    # this module for the read path. Deferring breaks the cycle.
    from app.api import routes as R

    global _BUILDING
    _BUILDING = True
    try:
        return _build_all_inner(R, s, trade_date, charts)
    finally:
        _BUILDING = False


def _build_all_inner(R, s, trade_date, charts) -> dict[str, Any]:

    stats: dict[str, Any] = {"trade_date": trade_date, "routes": {}, "bytes": 0,
                             "failed": []}

    # `scan` is cached at its MAXIMUM limit and sliced by the route. Caching per
    # limit would multiply the work by every value the frontend might send, and the
    # payload is small enough that over-fetching once a day is free.
    builders: list[tuple[str, Any]] = [
        ("regime", lambda: R.regime()),
        ("scan", lambda: R.scan(limit=500, trade_date=None)),
        ("flows", lambda: R.flows()),
        ("sectors", lambda: R.sectors(trade_date=None)),
        ("whats-new", lambda: R.whats_new(trade_date=None)),
        # One row per granularity. The dashboard opens on `broad`; the finer levels
        # are cached too because a level toggle that pays 8 seconds is a level toggle
        # nobody uses twice.
        *(
            (
                f"trending-sectors:{lvl}",
                lambda lvl=lvl: R.trending_sectors(trade_date=None, level=lvl),
            )
            for lvl in ("broad", "sector", "industry", "basic")
        ),
        # The default 10-session window only. A custom `days` is a deliberate query
        # and computes live, the same rule /api/scan applies to an explicit date.
        ("recent", lambda: R.recent(days=10, upto=None)),
        # The dashboard strip's slimmer cut of the same window. Cached separately so
        # the common page load reads one small row instead of slicing a 75 KB one.
        ("recent:summary", lambda: R.recent(days=10, upto=None, view="summary")),
        # The Factors screen (~1,600 names x 19 exposures, ~400 KB) and the dashboard's
        # shortlist-tilt chart. Built after `cli.py factors` in the daily workflow.
        ("factors", lambda: R.factors(trade_date=None)),
        ("factors:tilt", lambda: R.factor_tilt()),
    ]

    for route, fn in builders:
        t0 = time.time()
        try:
            payload = fn()
        except Exception as exc:  # noqa: BLE001
            # One bad route must not abort the rest. A partial cache is fine: every
            # uncached route simply computes live.
            log.error("cache_build_failed", route=route, error=repr(exc))
            stats["failed"].append(f"{route}: {type(exc).__name__}: {exc}")
            continue
        ms = int((time.time() - t0) * 1000)
        n = _store(route, payload, trade_date, ms, s)
        stats["routes"][route] = {"bytes": n, "build_ms": ms}
        stats["bytes"] += n
        log.info("cache_built", route=route, bytes=n, build_ms=ms)

    if charts:
        # Charts for the CURRENT shortlist only. These are the most expensive
        # payloads (~300 KB and ~4 s each live, because every indicator is recomputed
        # from ~790 bars) and the ones a user hits interactively, where latency is
        # felt most. Limited to today's candidates: caching all 3,170 verified
        # securities would be ~950 MB for charts nobody opened.
        rows = []
        try:
            with connection(s) as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT isin, symbol FROM momentum.candidate "
                    "WHERE trade_date = %s ORDER BY rank",
                    (trade_date,),
                )
                rows = list(cur.fetchall())
        except Exception as exc:  # noqa: BLE001
            log.error("cache_candidate_list_failed", error=repr(exc))

        for r in rows:
            for kind, fn in (
                ("history", lambda i=r["isin"]: R.history(isin=i, date_from=None, date_to=None)),
                ("snapshot", lambda i=r["isin"]: R.snapshot(isin=i, trade_date=None)),
            ):
                route = f"{kind}:{r['isin']}"
                t0 = time.time()
                try:
                    payload = fn()
                except Exception as exc:  # noqa: BLE001
                    log.warning("cache_chart_failed", route=route,
                                symbol=r["symbol"], error=repr(exc))
                    stats["failed"].append(f"{route}: {type(exc).__name__}")
                    continue
                ms = int((time.time() - t0) * 1000)
                n = _store(route, payload, trade_date, ms, s)
                stats["bytes"] += n
                stats["routes"][route] = {"bytes": n, "build_ms": ms}

    # Drop rows for older scans. Without this the table keeps every day's payloads
    # forever, and the chart entries are ~300 KB each.
    try:
        with connection(s, writable=True) as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM momentum.api_cache WHERE trade_date <> %s",
                        (trade_date,))
            stats["pruned"] = max(cur.rowcount, 0)
    except Exception as exc:  # noqa: BLE001
        log.warning("cache_prune_failed", error=repr(exc))
        stats["pruned"] = 0

    log.info("cache_build_done", **{k: v for k, v in stats.items() if k != "routes"})
    return stats


def status(settings: Settings | None = None) -> dict[str, Any]:
    """What is cached, for how long, and whether it matches the current scan."""
    s = settings or get_settings()
    latest = _latest_scan_date(s)
    try:
        with connection(s) as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT count(*) AS n, sum(bytes) AS bytes, max(built_at) AS built_at,
                       min(trade_date) AS lo, max(trade_date) AS hi
                  FROM momentum.api_cache
                """
            )
            row = cur.fetchone() or {}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "detail": repr(exc)}

    return {
        "available": bool(row.get("n")),
        "entries": row.get("n") or 0,
        "bytes": int(row.get("bytes") or 0),
        "built_at": row.get("built_at"),
        "cached_for": row.get("hi"),
        "latest_scan": latest,
        "fresh": bool(latest and row.get("hi") == latest and row.get("lo") == latest),
    }

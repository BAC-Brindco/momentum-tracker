"""Database access. Read-only on the pipeline, read-write only on `momentum`.

THE READ-ONLY GUARANTEE
-----------------------
This app must never touch bronze/silver/gold. Relying on "I remembered not to write
an INSERT" is not a guarantee -- one careless query in a future edit breaks it
silently, and the damage lands in a dataset that trading depends on.

So the guarantee is enforced by the server, not by discipline: `connection()` opens
every session with `default_transaction_read_only = on`, and any write raises
psycopg.errors.ReadOnlySqlTransaction. The ONE place that needs to write -- the
app's own `momentum` schema -- must ask for it explicitly via
`connection(writable=True)`, which is greppable and reviewable.

A stricter deployment should also give this app its own Postgres role with SELECT
on the pipeline schemas and full rights on `momentum` only. The session flag is the
belt; that role is the braces.
"""

from __future__ import annotations

import atexit
import threading
from contextlib import contextmanager
from typing import Any, Iterator, Sequence

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import Settings, get_settings

# ============================================================ connection pooling
#
# WHY THIS EXISTS, WITH THE NUMBER THAT FORCED IT
# -----------------------------------------------
# Every fetch_all()/fetch_one() used to open a brand-new connection: TCP, TLS
# handshake, two SET statements, commit, close. On loopback Postgres that is about
# 1 ms, so it was invisible for the entire local life of this app.
#
# Against Supabase it was measured at 996 ms PER HANDSHAKE. /api/scan makes ten
# such calls, so a single dashboard request spent ~10 seconds opening sockets before
# reading a useful byte, and a full page load took 55 seconds.
#
# One pool per DSN, so tests that pass a deliberately-broken Settings still fail on
# their own connection rather than poisoning the real pool.
#
# HOW THE READ-ONLY GUARANTEE SURVIVES POOLING
# --------------------------------------------
# This is the part that needed care. `SET default_transaction_read_only = on` is
# SESSION state, and a pooled connection outlives the borrow -- so naively setting it
# would leak read-only onto the next borrower, and a writable borrow would leak
# read-WRITE onto everyone after it. The second direction is the dangerous one: it
# would silently dissolve the guarantee that this app cannot write to
# bronze/silver/gold.
#
# So: `configure` sets read-only ON at connection creation, which makes it the
# DEFAULT state of every pooled connection. A writable borrow flips it off and flips
# it back in a finally. The common path therefore costs zero extra round trips, and
# the only way to end up writable is to ask for it explicitly and then fail to
# return -- which the finally covers, and which psycopg_pool would discard anyway.
#
# `SHOW default_transaction_read_only` remains the observable, so the guarantee is
# still checkable exactly as tests/test_db_readonly.py checks it.

_pools: dict[str, ConnectionPool] = {}
_pools_lock = threading.Lock()


def _dsn(s: Settings) -> str:
    return s.database_url


def _configure(conn: psycopg.Connection) -> None:
    """Runs ONCE per pooled connection, at creation."""
    s = get_settings()
    with conn.cursor() as cur:
        cur.execute(f"SET statement_timeout = {int(s.db_statement_timeout_s * 1000)}")
        # Read-only is the DEFAULT state of every connection in the pool. A writable
        # borrow opts out and restores it; see connection().
        cur.execute("SET default_transaction_read_only = on")
    conn.commit()


def _get_pool(s: Settings) -> ConnectionPool:
    dsn = _dsn(s)
    with _pools_lock:
        pool = _pools.get(dsn)
        if pool is None:
            pool = ConnectionPool(
                conninfo=dsn,
                min_size=max(1, s.db_pool_min),
                max_size=max(s.db_pool_min, s.db_pool_max),
                kwargs={"row_factory": dict_row, "autocommit": False},
                configure=_configure,
                # Do not block a request forever behind an exhausted or unreachable
                # pool: fail with a clear error instead of hanging the page.
                timeout=max(10.0, float(s.db_statement_timeout_s) / 4),
                # Recycle idle connections. A pooler or the database may drop one
                # after a period of inactivity, and a stale socket surfaces as a
                # confusing mid-query error rather than a connection error.
                max_idle=300.0,
                # Verify a connection is alive before handing it out. One cheap
                # round trip beats handing a dead socket to a request.
                check=ConnectionPool.check_connection,
                open=True,
                name=f"momentum-{abs(hash(dsn)) % 100000}",
            )
            _pools[dsn] = pool
        return pool


@atexit.register
def _close_pools() -> None:
    """Close pools at exit, quickly.

    A short timeout on purpose. psycopg_pool defaults to waiting 5 seconds per pool
    for its worker threads, and at interpreter shutdown those threads may already be
    unschedulable -- which prints

        couldn't stop thread 'momentum-...-worker-0' within 5.0 seconds

    after an otherwise clean run. Harmless, but it is exactly the kind of scary-
    looking line that gets mistaken for the cause of a real problem later. Nothing is
    lost by not waiting: every borrow commits or rolls back before it is returned, so
    there is no in-flight work for a graceful close to protect.
    """
    for pool in list(_pools.values()):
        try:
            pool.close(timeout=0.5)
        except Exception:  # noqa: BLE001 -- interpreter is shutting down
            pass
    _pools.clear()


@contextmanager
def connection(
    settings: Settings | None = None, *, writable: bool = False
) -> Iterator[psycopg.Connection]:
    s = settings or get_settings()
    with _get_pool(s).connection() as conn:
        if not writable:
            # Already read-only from _configure. Nothing to do, and therefore no
            # extra round trip on the path that virtually every request takes.
            yield conn
            return

        # Writable is opt-in, greppable, and reverted before the connection goes
        # back to the pool -- otherwise it would leak read-WRITE to later borrowers
        # and quietly dissolve the guarantee.
        with conn.cursor() as cur:
            cur.execute("SET default_transaction_read_only = off")
        conn.commit()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            try:
                conn.rollback()   # ensure no transaction is open before the SET
                with conn.cursor() as cur:
                    cur.execute("SET default_transaction_read_only = on")
                conn.commit()
            except Exception:  # noqa: BLE001
                # If the reset fails the connection is suspect; drop it rather than
                # return a possibly-writable session to the pool.
                conn.close()


def fetch_all(
    sql: str, params: Sequence[Any] | dict[str, Any] | None = None,
    settings: Settings | None = None,
) -> list[dict[str, Any]]:
    with connection(settings) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())


def fetch_one(
    sql: str, params: Sequence[Any] | dict[str, Any] | None = None,
    settings: Settings | None = None,
) -> dict[str, Any] | None:
    with connection(settings) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def execute_write(
    sql: str, params: Sequence[Any] | dict[str, Any] | None = None,
    settings: Settings | None = None,
) -> int:
    """Writes to the `momentum` schema only. Explicit by design -- see module docstring."""
    with connection(settings, writable=True) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return max(cur.rowcount, 0)

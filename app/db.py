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

from contextlib import contextmanager
from typing import Any, Iterator, Sequence

import psycopg
from psycopg.rows import dict_row

from .config import Settings, get_settings

_pool = None


def _dsn(s: Settings) -> str:
    return s.database_url


@contextmanager
def connection(
    settings: Settings | None = None, *, writable: bool = False
) -> Iterator[psycopg.Connection]:
    s = settings or get_settings()
    conn = psycopg.connect(_dsn(s), row_factory=dict_row, autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SET statement_timeout = {int(s.db_statement_timeout_s * 1000)}")
            if not writable:
                # The load-bearing line. Applies for the life of the session.
                cur.execute("SET default_transaction_read_only = on")
        conn.commit()
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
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

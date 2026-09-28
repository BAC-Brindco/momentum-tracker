"""The read-only guarantee is the app's most important structural property.

If this test ever fails, the scanner has become able to corrupt the price data its
own signals are computed from -- so it is pinned first, before any indicator.
"""

from __future__ import annotations

import psycopg
import pytest

from app.db import connection, fetch_one


def test_default_session_is_read_only():
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SHOW default_transaction_read_only")
        assert cur.fetchone()["default_transaction_read_only"] == "on"


def test_writing_market_data_is_refused_on_a_default_session():
    """Not "we don't write" -- "we cannot write". Enforced by Postgres, not by us.
    Only kite-sync, on an explicit writable borrow, may touch mkt.*."""
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE mkt.eod SET c_adj = c_adj WHERE false"
            )


def test_creating_a_table_is_refused_on_a_default_session():
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        with connection() as conn, conn.cursor() as cur:
            cur.execute("CREATE TABLE public._momentum_should_not_exist (x int)")


def test_writable_session_is_opt_in_and_visible():
    with connection(writable=True) as conn, conn.cursor() as cur:
        cur.execute("SHOW default_transaction_read_only")
        assert cur.fetchone()["default_transaction_read_only"] == "off"


def test_the_kite_panel_is_reachable_and_populated():
    row = fetch_one("SELECT max(trade_date) AS latest FROM mkt.eod")
    assert row is not None and row["latest"] is not None


# =============================================================================
# the failure mode POOLING introduces
# =============================================================================
def test_a_writable_borrow_does_not_leak_read_write_to_the_next_borrower():
    """The specific hazard of pooling this guarantee.

    `default_transaction_read_only` is SESSION state, and a pooled connection
    outlives the borrow. So a writable borrow that failed to revert would hand a
    read-WRITE session to every later borrower -- silently dissolving the property
    that this app cannot write to bronze/silver/gold.

    That direction is the dangerous one: nothing would error, and the next careless
    query in a future edit would land in the pipeline's data.

    With min_size=1 the borrow below is very likely the SAME physical connection,
    which is exactly the case that must not leak.
    """
    with connection(writable=True) as conn, conn.cursor() as cur:
        cur.execute("SHOW default_transaction_read_only")
        assert cur.fetchone()["default_transaction_read_only"] == "off"

    for _ in range(3):
        with connection() as conn, conn.cursor() as cur:
            cur.execute("SHOW default_transaction_read_only")
            assert cur.fetchone()["default_transaction_read_only"] == "on", (
                "a previous writable borrow leaked read-write into the pool"
            )


def test_the_server_still_refuses_a_write_after_a_writable_borrow():
    """Belt and braces: assert the REFUSAL, not just the setting.

    Reading the flag proves what Postgres reports; attempting the write proves what
    Postgres enforces. After pooling, only the second is conclusive.
    """
    with connection(writable=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1")

    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        with connection() as conn, conn.cursor() as cur:
            cur.execute("UPDATE gold.eod_adjusted SET c_adj = c_adj WHERE false")


def test_connections_are_actually_reused():
    """The point of the change. Same backend PID across borrows means no handshake.

    Measured before pooling: 996 ms per connect to Supabase, ten per /api/scan.
    """
    pids = []
    for _ in range(4):
        with connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_backend_pid() AS pid")
            pids.append(cur.fetchone()["pid"])
    assert len(set(pids)) < len(pids), f"no connection was reused: {pids}"

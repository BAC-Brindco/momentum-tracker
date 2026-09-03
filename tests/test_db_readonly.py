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


def test_writing_to_a_pipeline_table_is_refused_by_the_server():
    """Not "we don't write" -- "we cannot write". Enforced by Postgres, not by us."""
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE gold.eod_adjusted SET c_adj = c_adj WHERE false"
            )


def test_creating_a_table_is_refused_on_a_default_session():
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        with connection() as conn, conn.cursor() as cur:
            cur.execute("CREATE TABLE public._momentum_should_not_exist (x int)")


def test_writable_session_is_opt_in_and_visible():
    with connection(writable=True) as conn, conn.cursor() as cur:
        cur.execute("SHOW default_transaction_read_only")
        assert cur.fetchone()["default_transaction_read_only"] == "off"


def test_pipeline_is_reachable_and_has_the_expected_gold_table():
    row = fetch_one("SELECT max(trade_date) AS latest FROM gold.eod_adjusted")
    assert row is not None and row["latest"] is not None

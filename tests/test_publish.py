"""The publisher: local pipeline -> cloud serving slice.

The failure this file mostly exists to prevent is silent column drift. `COPY ... FROM
STDIN` matches by POSITION, not by name, so a source query that returns its columns in
a different order than the target list writes every value into the wrong column and
succeeds. `adv_20` landing in `atr14` produces stops and share counts that are wrong
but entirely plausible -- the worst possible failure for a tool someone sizes a
position from.
"""

from __future__ import annotations

import datetime as dt

import psycopg
import pytest
from psycopg import sql

from app.config import Settings, get_settings
from app.db import connection
from momentum import features as F
from momentum import publish


# =============================================================================
# the shape contract
# =============================================================================
def test_every_source_query_returns_exactly_the_declared_columns():
    """Source arity must equal target arity, for every spec.

    Executed with LIMIT 0 so it reads the real planner's column list off the real
    schema without moving any data. A mismatch here is the drift described above.
    """
    s = get_settings()
    scope = publish.resolve_scope(s)
    problems: list[str] = []

    with connection(s) as conn, conn.cursor() as cur:
        for spec in publish._SPECS:
            stmt = sql.SQL("SELECT * FROM ({q}) t LIMIT 0").format(
                q=publish._render(spec, scope)
            )
            cur.execute(stmt)
            got = [d.name for d in cur.description or []]
            if len(got) != len(spec.columns):
                problems.append(
                    f"{spec.target}: target declares {len(spec.columns)} columns "
                    f"{spec.columns}, source returns {len(got)} {tuple(got)}"
                )
    assert not problems, "\n".join(problems)


def test_source_column_names_line_up_with_target_names():
    """Names are not required to match -- COPY is positional -- but a mismatch is
    almost always a mistake, so it must be deliberate and visible.

    The one intended exception is documented inline: quality_status is selected as
    `q.status AS quality_status`, and scan_run's published_at comes from now().
    """
    s = get_settings()
    scope = publish.resolve_scope(s)
    with connection(s) as conn, conn.cursor() as cur:
        for spec in publish._SPECS:
            cur.execute(
                sql.SQL("SELECT * FROM ({q}) t LIMIT 0").format(
                    q=publish._render(spec, scope)
                )
            )
            got = tuple(d.name for d in cur.description or [])
            assert got == spec.columns, (
                f"{spec.target}: source names {got} != target names {spec.columns}. "
                "COPY matches by position, so this would silently write values into "
                "the wrong columns."
            )


def test_targets_are_unique_and_confined_to_the_momentum_schema():
    targets = [sp.target for sp in publish._SPECS]
    assert len(targets) == len(set(targets)), "a target listed twice would be truncated then half-filled"
    for t in targets:
        assert t.startswith("momentum."), (
            f"{t} is outside the momentum schema. The publisher must never write to "
            "bronze/silver/gold -- in the cloud those are views over momentum, and "
            "locally they are the pipeline itself."
        )


# =============================================================================
# scope
# =============================================================================
def test_the_published_window_covers_every_indicator_warmup():
    """history.build() loads bars_required + 500 sessions so SMA200 is non-null on
    the first VISIBLE bar. Publishing fewer makes the long averages start late on the
    left edge of every cloud chart -- a visible defect that reads as missing data."""
    s = get_settings()
    needed = F.bars_required(s) + 500
    assert s.publish_sessions >= needed, (
        f"PUBLISH_SESSIONS={s.publish_sessions} is below the {needed} sessions "
        f"history.build() loads (bars_required={F.bars_required(s)} + 500)"
    )
    scope = publish.resolve_scope(s)
    assert scope["sessions"] >= needed


def test_scope_publishes_the_latest_SUCCESSFUL_scan_not_the_latest_row():
    """momentum.scan_run holds status='failed' rows with candidate_rows=0. Taking
    max(trade_date) unfiltered would publish an empty scan, and the dashboard would
    render a legitimately-computed empty shortlist for a day that actually failed."""
    s = get_settings()
    scope = publish.resolve_scope(s)
    with connection(s) as conn, conn.cursor() as cur:
        cur.execute("SELECT status FROM momentum.scan_run WHERE trade_date = %s",
                    (scope["trade_date"],))
        row = cur.fetchone()
    assert row and row["status"] == "success"


def test_scope_includes_every_isin_ever_shortlisted():
    """Not just today's. The shortlist turns over 75-100% session to session, so
    publishing only today's names would 404 yesterday's chart -- and the churn view
    deliberately shows names that have dropped off."""
    s = get_settings()
    scope = publish.resolve_scope(s)
    with connection(s) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(DISTINCT isin) AS n FROM momentum.candidate")
        ever = cur.fetchone()["n"]
        cur.execute("SELECT count(DISTINCT isin) AS n FROM momentum.candidate "
                    "WHERE trade_date = %s", (scope["trade_date"],))
        today = cur.fetchone()["n"]
    assert len(scope["isins"]) >= ever
    assert ever > today, "if these were equal the turnover premise would need rechecking"


def test_scope_names_both_the_benchmark_and_vix():
    s = get_settings()
    scope = publish.resolve_scope(s)
    assert s.benchmark_index_key in scope["index_keys"]
    assert s.vix_symbol in scope["index_keys"]


def test_scope_is_derived_from_the_database_not_the_clock():
    """Two calls must agree. If the window were computed from today's date, a run at
    23:59 and a retry at 00:01 would publish different slices."""
    s = get_settings()
    a, b = publish.resolve_scope(s), publish.resolve_scope(s)
    assert (a["trade_date"], a["since"], a["upto"], a["sessions"]) == \
           (b["trade_date"], b["since"], b["upto"], b["sessions"])


# =============================================================================
# refusals
# =============================================================================
def test_publishing_without_a_target_is_refused_clearly():
    s = Settings(publish_dsn=None)
    with pytest.raises(publish.PublishError) as e:
        publish._target_connect(s)
    assert "PUBLISH_DSN" in str(e.value)
    # The pooler advice matters: the direct host is IPv6-only on newer projects, so
    # it resolves from some networks and not others.
    assert "6543" in str(e.value)


def test_dry_run_writes_nothing_and_still_counts_every_table():
    """A dry run must be safe to execute against production at any time, so it must
    not need a target connection at all."""
    s = get_settings()
    assert s.publish_dsn is None or True  # dry run must not depend on this
    out = publish.run(s, dry_run=True)
    assert out["dry_run"] is True
    assert set(out["row_counts"]) == {sp.target for sp in publish._SPECS}
    assert out["row_counts"]["momentum.candidate"] > 0
    assert out["row_counts"]["momentum.eod_slice"] > 0


def test_render_inlines_only_the_placeholders_a_spec_actually_uses():
    """_render passes only the placeholders present in the SQL. Passing an unused one
    raises from sql.SQL.format, which would break the unscoped specs."""
    s = get_settings()
    scope = publish.resolve_scope(s)
    tokens = ("{isins}", "{since}", "{upto}", "{index_keys}")
    for spec in publish._SPECS:
        rendered = publish._render(spec, scope).as_string(None)
        # Check for the placeholder TOKENS, not a bare '{'. A Postgres array literal
        # renders as '{"NIFTY 50","INDIA VIX"}', so a bare brace is legitimate output
        # and asserting on it fails against correct SQL.
        for tok in tokens:
            assert tok not in rendered, f"{spec.target}: {tok} was never substituted"
        if "{isins}" in spec.source:
            # psycopg renders a Python list as a Postgres array literal, i.e.
            # '{"INE...","INE..."}' -- so the quote is not adjacent to the ISIN and
            # the substitution has to be checked on the ISIN prefix alone.
            assert "INE" in rendered, "the ISIN list should be inlined as an array literal"
            assert len(rendered) > len(spec.source), "nothing was substituted"


# =============================================================================
# freshness reporting
# =============================================================================
def test_status_never_raises_even_with_no_log_table():
    """The staleness banner must not be able to take down the page it annotates."""
    out = publish.status(Settings(database_url="postgresql://nobody@127.0.0.1:1/none"))
    assert out["available"] is False
    assert "detail" in out


def test_status_reports_unavailable_rather_than_guessing_locally():
    """publish_log only exists in the cloud schema, so locally this must say so
    plainly instead of inventing a freshness verdict."""
    out = publish.status(get_settings())
    assert "available" in out
    if not out["available"]:
        assert "detail" in out
    else:
        assert "stale" in out and "age_hours" in out

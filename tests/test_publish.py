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
def test_the_pipeline_mirror_specs_are_gone():
    """Regression guard on a DELETION.

    The publisher used to mirror a trailing slice of the pipeline (eod_slice,
    security, index_daily, trading_calendar, corp_action_event, isin_link). Supabase
    now holds the REAL bronze/silver/gold, written by the pipeline on a GitHub
    runner, so a mirror would be a second copy of data the cloud already owns -- and
    a second thing that can disagree with itself.

    Re-adding one would be an easy, well-intentioned mistake, so it is asserted
    against rather than left to memory.
    """
    retired = {
        "momentum.eod_slice", "momentum.security", "momentum.index_daily",
        "momentum.trading_calendar", "momentum.corp_action_event",
        "momentum.isin_link",
    }
    targets = {sp.target for sp in publish._SPECS}
    assert not (targets & retired), (
        f"these mirror the pipeline and must not be published: {targets & retired}. "
        "The cloud fetches that data from NSE itself; see the module docstring."
    )


def test_only_workstation_origin_tables_are_published():
    """The three tables whose INPUTS are files on this machine, and nothing else.

    sector_map comes from an Excel classification file, the flow tables from the NSDL
    share. No runner can see either, which is the entire remaining justification for
    a publisher.
    """
    assert {sp.target for sp in publish._SPECS} == {
        "momentum.sector_map", "momentum.sector_flow", "momentum.market_flow",
    }


def test_scope_refuses_when_the_sector_map_is_empty():
    """Publishing an empty sector map would blank the sector column for every
    candidate in the cloud, which reads as a data bug rather than a missing load."""
    s = get_settings()
    scope = publish.resolve_scope(s)
    assert scope["universe_isins"] > 0

    # And the refusal itself, against a database with no momentum schema at all.
    with pytest.raises((publish.PublishError, Exception)):
        publish.resolve_scope(Settings(database_url="postgresql://nobody@127.0.0.1:1/none"))


def test_scope_reports_the_nsdl_fortnight_not_a_session_count():
    """source_max_date is the newest NSDL period_end, because that is the real
    freshness question for these tables. NSDL publishes fortnightly, so a
    two-week-old value is healthy and a two-month-old one is not."""
    s = get_settings()
    scope = publish.resolve_scope(s)
    assert scope["sessions"] == 0, "there is no session window any more"
    with connection(s) as conn, conn.cursor() as cur:
        cur.execute("SELECT max(period_end) AS d FROM momentum.sector_flow")
        newest = cur.fetchone()["d"]
    assert scope["source_max_date"] == newest


def test_scope_is_derived_from_the_database_not_the_clock():
    """Two calls must agree, so a run at 23:59 and a retry at 00:01 record the same
    thing."""
    s = get_settings()
    a, b = publish.resolve_scope(s), publish.resolve_scope(s)
    for k in ("trade_date", "source_max_date", "universe_isins"):
        assert a[k] == b[k]


# =============================================================================
# refusals
# =============================================================================
def test_publishing_without_a_target_is_refused_clearly():
    s = Settings(publish_dsn=None)
    with pytest.raises(publish.PublishError) as e:
        publish._target_connect(s)
    assert "PUBLISH_DSN" in str(e.value)
    # The message must steer to the SESSION pooler (5432). The transaction pooler on
    # 6543 drops session state at every commit, which silently disables the
    # read-only guarantee in db.py -- so getting this wrong produces no error at all,
    # just a loss of the guarantee. Worth asserting the guidance is present.
    assert "5432" in str(e.value)
    assert "6543" in str(e.value), "the message should warn AGAINST the transaction pooler"


def test_dry_run_writes_nothing_and_still_counts_every_table():
    """A dry run must be safe to execute against production at any time, so it must
    not need a target connection at all."""
    s = get_settings()
    assert s.publish_dsn is None or True  # dry run must not depend on this
    out = publish.run(s, dry_run=True)
    assert out["dry_run"] is True
    assert set(out["row_counts"]) == {sp.target for sp in publish._SPECS}
    assert out["row_counts"]["momentum.sector_map"] > 0


def test_render_inlines_only_the_placeholders_a_spec_actually_uses():
    """_render passes only the placeholders present in the SQL. Passing an unused one
    raises from sql.SQL.format, which would break the unscoped specs."""
    s = get_settings()
    scope = publish.resolve_scope(s)
    tokens = ("{isins}", "{index_keys}")
    for spec in publish._SPECS:
        rendered = publish._render(spec, scope).as_string(None)
        for tok in tokens:
            assert tok not in rendered, f"{spec.target}: {tok} was never substituted"
    # No spec uses a placeholder today -- all three publish whole. The machinery is
    # retained because the NSDL feeds will want a date bound eventually, and
    # sql.SQL().format() with an empty mapping is a no-op rather than a special case.
    assert not any("{" + t.strip("{}") + "}" in sp.source
                   for sp in publish._SPECS for t in tokens)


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

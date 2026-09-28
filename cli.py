"""CLI. `momentum <command>` -- or `python -m cli <command>` without installing.

Windows console note: the default code page is cp1252, which cannot encode the rupee
sign, so any output containing it raises UnicodeEncodeError mid-print and truncates
the report. stdout is reconfigured to UTF-8 at import rather than dropping the symbol
-- the numbers are rupees and the output should say so.
"""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import typer

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

app = typer.Typer(no_args_is_help=True, help="Momentum tracker over the nse-eod gold panel.")
R = "₹"


@app.command("migrate")
def migrate_cmd() -> None:
    """Create the `momentum` schema. Idempotent; touches nothing in the pipeline."""
    from app.config import PROJECT_ROOT
    from app.db import connection

    applied = []
    for sql_file in sorted((PROJECT_ROOT / "migrations").glob("*.sql")):
        with connection(writable=True) as conn, conn.cursor() as cur:
            cur.execute(sql_file.read_text(encoding="utf-8"))
        applied.append(sql_file.name)
        typer.echo(f"applied {sql_file.name}")
    if not applied:
        typer.echo("no migrations found")


@app.command("doctor")
def doctor_cmd() -> None:
    """Check config, the pipeline connection, the read-only guarantee, and freshness."""
    import psycopg

    from app.config import get_settings
    from app.db import connection, fetch_one
    from momentum import loader

    s = get_settings()
    typer.echo("--- config ---")
    typer.echo(f"  database_url   : {s.database_url.split('@')[-1]}")
    typer.echo(f"  benchmark      : {s.benchmark}")
    typer.echo(f"  book / risk    : {R}{s.book_value:,.0f} @ {s.risk_pct * 100:.2f}% "
               f"= {R}{s.risk_budget_full:,.0f} per trade")
    typer.echo(f"  gate           : ADV >= {R}{s.adv_floor:,.0f}, close >= {R}{s.price_floor:,.0f}, "
               f"series {s.universe_series}")
    typer.echo(f"  vix            : {'configured' if s.vix_table else 'UNAVAILABLE (no feed in DB)'}")

    typer.echo("--- pipeline (read-only) ---")
    ok = True
    try:
        with connection() as conn, conn.cursor() as cur:
            cur.execute("SHOW default_transaction_read_only")
            ro = cur.fetchone()["default_transaction_read_only"]
        typer.echo(f"  session read-only: {ro}")
        if ro != "on":
            typer.secho("  FAIL: sessions are not read-only", fg="red")
            ok = False
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"  FAIL: cannot connect: {exc}", fg="red")
        raise typer.Exit(2) from exc

    try:
        with connection() as conn, conn.cursor() as cur:
            cur.execute("UPDATE mkt.eod SET c_adj = c_adj WHERE false")
        typer.secho("  FAIL: a write to gold SUCCEEDED on a read-only session", fg="red")
        ok = False
    except psycopg.errors.ReadOnlySqlTransaction:
        typer.echo("  write to gold correctly refused")

    latest = loader.latest_trade_date(s)
    typer.echo(f"  kite panel latest: {latest}")
    q = fetch_one("SELECT count(*) AS n FROM mkt.tradeable_universe WHERE trade_date = %s",
                  (latest,))
    typer.echo(f"  verified universe on that date: {q['n'] if q else 0}")

    typer.echo("--- app schema ---")
    for t in ("sector_map", "scan_run", "candidate", "signal_hit"):
        row = fetch_one(f"SELECT count(*) AS n FROM momentum.{t}")
        typer.echo(f"  momentum.{t:<12} {row['n'] if row else 0} rows")

    scan_row = fetch_one(
        "SELECT trade_date, status, candidate_rows, regime_state FROM momentum.scan_run "
        "ORDER BY trade_date DESC LIMIT 1"
    )
    if scan_row is None:
        typer.secho("  no scan yet -- run: momentum recompute-scan", fg="yellow")
    else:
        fresh = "CURRENT" if scan_row["trade_date"] == latest else "STALE"
        typer.echo(
            f"  latest scan    : {scan_row['trade_date']} [{fresh}] "
            f"{scan_row['status']} {scan_row['candidate_rows']} candidates "
            f"regime={scan_row['regime_state']}"
        )
        if fresh == "STALE":
            typer.secho(
                f"  the pipeline has {latest} but the scan is for "
                f"{scan_row['trade_date']} -- run: momentum recompute-scan",
                fg="yellow",
            )

    # --- sectoral liquidity freshness -------------------------------------------
    # Reported here so the fortnightly panel's staleness is answerable from the
    # terminal rather than only by opening the dashboard and reading a period label.
    #
    # NOT status-affecting, deliberately: a stale FPI panel does not stop the app
    # serving, and /api/health takes the same line on a missing sector map. It warns
    # in yellow and leaves the exit code alone.
    typer.echo("--- sectoral liquidity ---")
    try:
        from momentum import flows as flows_mod

        fl = flows_mod.sector_liquidity(s)
        fr = fl.get("freshness") or {}
        if not fl.get("available"):
            typer.secho("  no FPI flows loaded -- run: momentum load-flows", fg="yellow")
        else:
            typer.echo(f"  loaded period  : {fl['period_label']}")
        if fr.get("expected_period_label"):
            typer.echo(f"  should be      : {fr['expected_period_label']} "
                       f"(NSDL + {fr['publication_lag_days']}d publication lag)")
        if fr.get("behind"):
            typer.secho(
                f"  BEHIND by {fr['periods_behind']} period(s) -- run: momentum load-flows",
                fg="yellow",
            )
        elif fl.get("available"):
            typer.secho("  current", fg="green")
        if fr.get("market_days_behind") is not None:
            typer.echo(f"  daily DII/FPI  : {fr['market_as_of']} "
                       f"({fr['market_days_behind']}d ago)")
        if fr.get("check_due"):
            typer.secho(
                f"  CHECK DUE ({fr['check_on']}): {fr['check_question']} "
                + ("Not advancing on its own." if fr.get("behind")
                   else "Advanced without a manual run."),
                fg="cyan",
            )
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"  flows check unavailable: {type(exc).__name__}: {exc}", fg="yellow")

    typer.secho("ok" if ok else "problems found", fg="green" if ok else "red")
    raise typer.Exit(0 if ok else 2)


@app.command("load-sectors")
def load_sectors_cmd(
    path: Path | None = typer.Option(None, "--path", help="classification .xlsx"),
) -> None:
    """Load the external sector classification into momentum.sector_map (ISIN-keyed)."""
    from momentum import sectors

    stats = sectors.load(path)
    for k, v in stats.items():
        typer.echo(f"  {k:<26} {v}")
    if stats["unresolved_symbols"]:
        typer.secho(
            f"  {stats['unresolved_symbols']} symbol(s) did not resolve to an ISIN "
            "(BSE-only codes and delisted names); they get sector=NULL and are "
            "excluded from sector ranking rather than bucketed as 'Unknown'.",
            fg="yellow",
        )


@app.command("load-flows")
def load_flows_cmd(
    path: Path | None = typer.Option(None, "--path", help="nsdl_fpi data/out directory"),
    editions: int | None = typer.Option(None, "--editions", help="NSDL editions to keep (default from config)"),
) -> None:
    """Snapshot NSDL FPI sector flows + market-wide DII into the momentum schema.

    Worth running when a new NSDL fortnight publishes -- roughly twice a month, not
    daily. FPI sector data has no daily granularity and DII has no sector breakdown
    at all; see momentum/flows.py.
    """
    from momentum import flows

    stats = flows.load(path, editions)
    for k, v in stats.items():
        if k == "fpi_unmapped_sectors" and v:
            typer.secho(f"  {k:<24} {len(v)} -> {', '.join(v[:6])}", fg="yellow")
        else:
            typer.echo(f"  {k:<24} {v}")

    p = flows.sector_liquidity()
    if not p["available"]:
        typer.secho("  no sector flows stored", fg="red")
        raise typer.Exit(1)
    typer.echo("")
    typer.secho(f"  {p['period_label']}  (fortnightly)", bold=True)
    for x in p["sectors"]:
        v = x["net_inr_cr"] or 0.0
        typer.echo(
            f"    {x['rank']:<3}{x['sector']:<28}{R}{v:>12,.0f} cr   {x['direction'] or ''}"
        )
    for m in p["market"] or []:
        typer.echo(
            f"    {m['investor']} 20d net {R}{m['net_20d_inr_cr']:,.0f} cr "
            f"as of {m['as_of']} ({m['scope']})"
        )


@app.command("recompute-scan")
def recompute_scan_cmd(
    date: str | None = typer.Option(None, "--date", help="YYYY-MM-DD; default = latest in gold"),
    limit: int = typer.Option(15, "--show", help="rows to print"),
    dry_run: bool = typer.Option(False, "--dry-run", help="compute but do not persist"),
) -> None:
    """Rebuild the scan for a date and persist it idempotently.

    Intended to run after the pipeline's ~19:00 IST run-daily.
    """
    from momentum import scan as scan_mod
    from momentum import store

    d = dt.date.fromisoformat(date) if date else None
    try:
        res = scan_mod.run(d, persist=not dry_run)
    except Exception as exc:  # noqa: BLE001
        if d is not None:
            store.mark_failed(d, "cli", f"{type(exc).__name__}: {exc}")
        typer.secho(f"scan failed: {type(exc).__name__}: {exc}", fg="red")
        raise typer.Exit(2) from exc

    rg, cands = res["regime"], res["candidates"]
    typer.echo("")
    typer.secho(f"SCAN {res['trade_date']}   config {store.config_hash()}", bold=True)
    typer.echo(f"  regime    : {rg.state} (risk x{rg.risk_multiplier}) -- {rg.reason}")
    idx = f"{rg.index_vs_200dma * 100:+.2f}%" if rg.index_vs_200dma is not None else "n/a"
    typer.echo(f"  benchmark : {rg.benchmark} {idx} vs 200DMA, rising={rg.index_rising}")
    typer.echo(f"  breadth   : {rg.breadth_pct:.1f}%" if rg.breadth_pct is not None else "  breadth   : n/a")
    typer.echo(f"  vix       : {rg.vix if rg.vix is not None else 'unavailable (no feed in DB)'}")
    c = res["counts"]
    typer.echo(
        f"  funnel    : {c['universe_rows']} gated -> {c['gated_rows']} with history "
        f"-> {c['strong_rs_rows']} strong RS -> {len(cands)} candidates"
    )
    if res["notes"]:
        typer.secho(f"  note      : {res['notes']}", fg="yellow")
    if dry_run:
        typer.secho("  DRY RUN -- nothing written", fg="yellow")

    if not cands:
        typer.echo("\n  no candidates today")
        return

    typer.echo("")
    typer.echo(
        f"  {'#':<4}{'SYMBOL':<13}{'SECTOR':<20}{'RS':>5}{'CONV':>6}"
        f"{'ENTRY':>10}{'STOP':>10}{'1R':>9}{'SHARES':>8}{'%BOOK':>7}  SIGNALS"
    )
    for x in cands[:limit]:
        typer.echo(
            f"  {x['rank']:<4}{x['symbol']:<13}{(x['sector'] or '-')[:19]:<20}"
            f"{(x['rs_pctile'] or 0) * 100:>4.0f}%{x['conviction']:>6.1f}"
            f"{x['entry_ref']:>10.2f}{x['stop']:>10.2f}{x['one_r']:>9.2f}"
            f"{x['shares']:>8}{(x['pct_book'] or 0) * 100:>6.1f}%  "
            f"{','.join(x['signals'])}"
            + ("  [DIP]" if x["trader_sheet"] else "")
            + ("  [" + ",".join(x["breach_flags"]) + "]" if x["breach_flags"] else "")
        )

    from momentum import sizing

    heat = sizing.prospective_heat(cands)
    typer.echo("")
    typer.echo(
        f"  prospective heat {heat['prospective_heat_pct']:.2f}% of "
        f"{heat['heat_cap_pct']:.1f}% cap | {heat['candidate_count']} candidates | "
        f"max sector {heat['max_sector']} at {heat['max_sector_pct_book']:.1f}% "
        f"of {heat['sector_cap_pct']:.0f}% cap"
    )
    typer.echo("  entries are NEXT-OPEN references; this is an end-of-day scan")


users_app = typer.Typer(no_args_is_help=True, help="Manage dashboard logins.")
app.add_typer(users_app, name="users")


@users_app.command("add")
def users_add_cmd(
    user_id: str = typer.Argument(..., help="login id, e.g. parv"),
    name: str | None = typer.Option(None, "--name", help="display name"),
    role: str = typer.Option("admin", "--role"),
    password: str | None = typer.Option(
        None,
        "--password",
        help="NOT RECOMMENDED: appears in shell history and the process list. "
        "Omit it and you will be prompted invisibly instead.",
    ),
) -> None:
    """Add or update a login. Prompts for the password invisibly by default.

    Only a scrypt hash is stored. The plaintext is never written to the users file,
    a log, or the process table.
    """
    from app import auth

    pw = password
    if pw is None:
        pw = typer.prompt("Password", hide_input=True, confirmation_prompt=True)
    if len(pw) < 8:
        typer.secho(
            "  refusing: password shorter than 8 characters. This gate is the only "
            "thing in front of your book value and pre-execution shortlist.",
            fg="red",
        )
        raise typer.Exit(2)

    existed = auth.get_user(user_id) is not None
    auth.upsert_user(user_id, pw, name=name, role=role)
    typer.secho(
        f"  {'updated' if existed else 'added'} {user_id.lower()} (role={role})",
        fg="green",
    )
    typer.echo(f"  stored: {auth.USERS_FILE}  (hash only, gitignored)")
    if not existed and len(auth.list_users()) == 1:
        typer.secho(
            "  the login gate is now ARMED -- the dashboard will require sign-in",
            fg="yellow",
        )


@users_app.command("list")
def users_list_cmd() -> None:
    """Show configured logins. Never shows or reconstructs a password."""
    from app import auth

    us = auth.list_users()
    if not us:
        typer.secho("  no accounts -- the dashboard is OPEN", fg="yellow")
        typer.echo("  add one with: momentum users add <id>")
        raise typer.Exit(0)
    typer.echo(f"  {'ID':<16}{'NAME':<24}{'ROLE':<10}HASH")
    for u in us:
        typer.echo(
            f"  {u.user_id:<16}{u.name[:23]:<24}{u.role:<10}"
            f"{u.password_hash.split('$')[0]}$...{u.password_hash[-6:]}"
        )
    typer.echo(f"\n  gate: ARMED ({len(us)} account(s))")


@users_app.command("remove")
def users_remove_cmd(user_id: str = typer.Argument(...)) -> None:
    """Remove a login. Takes effect immediately -- existing sessions stop working
    on their next request, because every request re-checks the user exists."""
    from app import auth

    if auth.remove_user(user_id):
        typer.secho(f"  removed {user_id.lower()}", fg="green")
        if not auth.list_users():
            typer.secho("  NO ACCOUNTS LEFT -- the dashboard is now OPEN", fg="red")
    else:
        typer.secho(f"  no such user: {user_id}", fg="yellow")
        raise typer.Exit(1)


@users_app.command("export")
def users_export_cmd() -> None:
    """Emit the accounts as one line of JSON, for AUTH_USERS_JSON in a container.

    Contains scrypt HASHES, never plaintext -- a hash cannot be replayed as a
    password. It is still secret material: paste it into the host's environment-variable
    UI, not into a repo, a ticket or a chat message.
    """
    import json as _json

    from app import auth

    us = auth.list_users()
    if not us:
        typer.secho("  no accounts to export", fg="yellow")
        raise typer.Exit(1)
    # The key is "id", NOT "user_id". auth.list_users() reads u.get("id") and drops
    # any record without it, so a payload keyed on "user_id" parses cleanly, yields
    # zero accounts, and -- were it not for the public-bind guard -- would disarm the
    # gate rather than fail. Keep this aligned with list_users().
    payload = {
        "users": [
            {"id": u.user_id, "name": u.name, "role": u.role,
             "password_hash": u.password_hash}
            for u in us
        ]
    }
    typer.secho(f"  AUTH_USERS_JSON  ({len(us)} accounts)", fg="green")
    typer.echo(_json.dumps(payload, separators=(",", ":")))
    typer.echo()
    typer.secho(
        "  Also set AUTH_SECRET to a long random string. Without it the container "
        "generates a new signing key on every deploy and everyone is logged out.",
        fg="yellow",
    )


@users_app.command("check")
def users_check_cmd() -> None:
    """Report the gate's posture: accounts, transport safety, cookie flags."""
    from app import auth
    from app.config import get_settings

    s = get_settings()
    us = auth.list_users()
    typer.echo(f"  accounts        : {len(us)}")
    typer.secho(
        f"  gate            : {'ARMED' if us else 'OPEN (no accounts)'}",
        fg="green" if us else "red",
    )
    ok, why = auth.transport_is_safe(s)
    typer.secho(f"  transport       : {'OK' if ok else 'UNSAFE'} - {why}",
                fg="green" if ok else "red")
    typer.echo(f"  bind            : {s.host}:{s.port}")
    typer.echo(f"  session length  : {s.auth_session_hours}h")
    typer.echo(f"  lockout         : {s.auth_max_attempts} tries / {s.auth_lockout_minutes} min")
    typer.echo(f"  cookie secure   : {s.auth_cookie_secure} (set true only behind TLS)")
    typer.echo(f"  users file      : {auth.USERS_FILE}")
    typer.echo(f"  secret file     : {auth.SECRET_FILE}")


@app.command("publish")
def publish_cmd(
    dry_run: bool = typer.Option(
        False, "--dry-run", help="count what would be sent, write nothing"
    ),
) -> None:
    """Push the serving slice to the cloud database (PUBLISH_DSN).

    One-way: nothing in the cloud is ever read back as scan input, so a bad cloud
    copy cannot contaminate the panel. One transaction, so a reader sees either the
    whole previous publish or the whole new one.
    """
    from momentum import publish

    try:
        out = publish.run(dry_run=dry_run)
    except publish.PublishError as exc:
        typer.secho(f"  refused: {exc}", fg="red")
        raise typer.Exit(2) from exc

    head = "would publish" if out["dry_run"] else "published"
    typer.secho(f"  {head} workstation-origin tables", fg="green")
    typer.echo(f"    latest scan     : {out['trade_date']}")
    typer.echo(f"    NSDL flows as of: {out['source_max_date']}  (fortnightly, so this lags)")
    typer.echo(f"    securities mapped: {out.get('universe_isins', 0)}")
    if out.get("warning"):
        typer.secho(f"    WARNING: {out['warning']}", fg="yellow")
    total = 0
    for tbl, n in out["row_counts"].items():
        typer.echo(f"      {tbl:<34}{n:>9,}")
        total += n
    typer.echo(f"      {'TOTAL':<34}{total:>9,}")


@app.command("publish-status")
def publish_status_cmd() -> None:
    """Report the most recent publish attempt recorded in publish_log."""
    from momentum import publish

    st = publish.status()
    if not st.get("available"):
        typer.secho(f"  {st.get('detail')}", fg="yellow")
        raise typer.Exit(1)
    colour = "red" if st.get("status") == "failed" else (
        "yellow" if st.get("stale") else "green"
    )
    typer.secho(f"  status      : {st['status']}", fg=colour)
    typer.echo(f"  scan date   : {st.get('trade_date')}")
    typer.echo(f"  panel max   : {st.get('source_max_date')}")
    typer.echo(f"  finished    : {st.get('finished_at')}")
    typer.echo(f"  age (hours) : {st.get('age_hours')}")
    typer.echo(f"  sessions    : {st.get('sessions')}   ISINs: {st.get('isins')}")
    if st.get("error"):
        typer.secho(f"  error       : {st['error']}", fg="red")


@app.command("build-cache")
def build_cache_cmd(
    no_charts: bool = typer.Option(False, "--no-charts", help="dashboard payloads only"),
) -> None:
    """Precompute the dashboard payloads for the latest scan.

    Run once per scan, not per request. Measured against Supabase, a live dashboard
    load cost 55s, 20s after connection pooling, and one row read per endpoint once
    cached -- because the answers change exactly once a day and recomputing them per
    request pays that daily cost on every page view.

    Safe to re-run: it rebuilds every entry and prunes rows from older scans.
    """
    from momentum import cache

    try:
        out = cache.build_all(charts=not no_charts)
    except RuntimeError as exc:
        typer.secho(f"  {exc}", fg="red")
        raise typer.Exit(2) from exc

    typer.secho(f"  cached for {out['trade_date']}", fg="green")
    dash = [(k, v) for k, v in out["routes"].items() if ":" not in k]
    charts = [(k, v) for k, v in out["routes"].items() if ":" in k]
    for k, v in dash:
        typer.echo(f"    {k:<22}{v['bytes']:>9,} B   built in {v['build_ms']:>6,} ms")
    if charts:
        tb = sum(v["bytes"] for _, v in charts)
        tm = sum(v["build_ms"] for _, v in charts)
        typer.echo(f"    {'charts ('+str(len(charts))+' payloads)':<22}{tb:>9,} B   "
                   f"built in {tm:>6,} ms")
    typer.echo(f"    {'TOTAL':<22}{out['bytes']:>9,} B")
    if out.get("pruned"):
        typer.echo(f"    pruned {out['pruned']} row(s) from earlier scans")
    for f in out.get("failed", []):
        typer.secho(f"    FAILED {f}", fg="yellow")


@app.command("cache-status")
def cache_status_cmd() -> None:
    """What is cached, and whether it matches the current scan."""
    from momentum import cache

    st = cache.status()
    if not st.get("available"):
        typer.secho(f"  nothing cached ({st.get('detail','empty')})", fg="yellow")
        raise typer.Exit(1)
    typer.secho(f"  entries      : {st['entries']}",
                fg="green" if st["fresh"] else "yellow")
    typer.echo(f"  size         : {st['bytes']:,} B")
    typer.echo(f"  built_at     : {st['built_at']}")
    typer.echo(f"  cached for   : {st['cached_for']}")
    typer.echo(f"  latest scan  : {st['latest_scan']}")
    typer.secho(
        f"  fresh        : {st['fresh']}"
        + ("" if st["fresh"] else "  -- routes will compute LIVE until rebuilt"),
        fg="green" if st["fresh"] else "yellow",
    )


@app.command("check-fresh")
def check_fresh_cmd(
    require_current: bool = typer.Option(
        True,
        "--require-current/--allow-stale",
        help="exit 2 unless the pipeline panel is newer than the stored scan",
    ),
) -> None:
    """Freshness gate for the nightly job. Exit 0 = safe to rebuild, 2 = do not.

    A scan built on a panel that did not advance is yesterday's shortlist wearing
    today's date. The nightly batch calls this FIRST and aborts on 2, so a failed
    pipeline run cannot silently produce a "new" list.
    """
    from app.db import fetch_one
    from momentum import loader

    latest = loader.latest_trade_date()
    scan = fetch_one(
        "SELECT trade_date FROM momentum.scan_run WHERE status = 'success' "
        "ORDER BY trade_date DESC LIMIT 1"
    )
    scanned = scan["trade_date"] if scan else None

    typer.echo(f"  pipeline panel latest : {latest}")
    typer.echo(f"  scan built for        : {scanned}")

    if latest is None:
        typer.secho("  FAIL: the price panel is empty", fg="red")
        raise typer.Exit(2)
    if scanned is None:
        typer.secho("  no scan yet -- safe to build the first one", fg="green")
        raise typer.Exit(0)
    if latest > scanned:
        typer.secho(
            f"  panel advanced ({scanned} -> {latest}) -- safe to rebuild", fg="green"
        )
        raise typer.Exit(0)
    if latest == scanned:
        msg = "panel has not advanced; the current scan already covers it"
        if require_current:
            typer.secho(f"  {msg} -- nothing to do", fg="yellow")
            raise typer.Exit(1)
        typer.echo(f"  {msg}")
        raise typer.Exit(0)

    typer.secho(
        f"  FAIL: scan date {scanned} is AHEAD of the panel {latest}", fg="red"
    )
    raise typer.Exit(2)


@app.command("whats-new")
def whats_new_cmd(
    date: str | None = typer.Option(None, "--date", help="YYYY-MM-DD"),
) -> None:
    """What changed since the previous scan: new recos, drops, time on list."""
    from momentum import churn

    d = dt.date.fromisoformat(date) if date else None
    w = churn.whats_new(d)
    if not w.get("available"):
        typer.secho(f"  {w.get('reason')}", fg="yellow")
        return

    c = w["counts"]
    typer.echo("")
    typer.secho(
        f"  {w['as_of']} vs {w['compared_to']}  "
        f"({c['candidates']} candidates: {c['new']} NEW, {c['carried']} carried, "
        f"{c['dropped']} dropped)",
        bold=True,
    )

    if w["new_entries"]:
        typer.echo("")
        typer.secho("  NEW TODAY", fg="green", bold=True)
        for r in w["new_entries"]:
            typer.echo(
                f"    #{r['rank']:<3}{r['symbol']:<13}{(r['sector'] or '-')[:22]:<24}"
                f"conv {r['conviction']:<5}{R}{r['entry_ref']:>10,.2f}  "
                f"stop {R}{r['stop']:>9,.2f}  {r['shares']:>6} sh  "
                f"{','.join(r['signals'])}"
                + ("  [DIP]" if r["trader_sheet"] else "")
            )

    if w["dropped"]:
        typer.echo("")
        typer.secho("  DROPPED OFF", fg="red", bold=True)
        for r in w["dropped"]:
            typer.echo(
                f"    {r['symbol']:<13}{(r['sector'] or '-')[:22]:<24}"
                f"was #{r['prior_rank']}, conv {r['prior_conviction']}"
            )

    if w["carried"]:
        typer.echo("")
        typer.echo("  CARRIED OVER")
        for r in sorted(w["carried"], key=lambda x: x["rank"]):
            mv = r["rank_change"]
            arrow = "  " if not mv else (f"+{mv}" if mv > 0 else str(mv))
            typer.echo(
                f"    #{r['rank']:<3}{r['symbol']:<13}rank {arrow:>4}  "
                f"conv {r['conviction']:<5}({r['conviction_change'] or 0:+.2f})  "
                f"day {r['days_on_list']} on list, first seen {r['first_seen']}"
            )


@app.command("kite-sync")
def kite_sync_cmd(
    target: str = typer.Option("default", help="default (DATABASE_URL), cloud (PUBLISH_DSN), or both"),
    full: bool = typer.Option(False, "--full", help="refetch every instrument's whole history"),
    symbols: str = typer.Option("", help="comma-separated symbols only (debugging)"),
) -> None:
    """Refresh the tracker's own EOD panel (mkt schema) from Kite Connect.

    Instruments, NIFTY 50 / INDIA VIX / NIFTY 500, and daily bars for every NSE equity.
    Replaces the nse_eod_pipeline dependency. Needs today's Kite token (see
    kite-login) and migration 006. Exit 1 on a partial run, 2 on failure.
    """
    from momentum import kite_data

    targets = ["default", "cloud"] if target == "both" else [target]
    try:
        out = kite_data.run(
            targets, full=full,
            symbols=[x.strip().upper() for x in symbols.split(",") if x.strip()] or None,
        )
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"  kite-sync failed: {type(exc).__name__}: {exc}", fg="red")
        raise typer.Exit(2) from exc
    b = out.get("bars", {})
    typer.secho(
        f"  latest bar {out.get('latest_bar')}: {b.get('fetched')} updated, {b.get('new')} new, "
        f"{b.get('refetched')} re-adjusted, {b.get('errors')} errors in {b.get('secs')}s",
        fg="green" if not b.get("errors") else "yellow",
    )
    if b.get("errors"):
        raise typer.Exit(1)


@app.command("kite-login")
def kite_login_cmd(
    force: bool = typer.Option(False, "--force", help="log in even if today's token still works"),
) -> None:
    """Log in to Kite with TOTP and store today's token in momentum.kite_session.

    Runs in GitHub Actions (the "Kite login" workflow, and first in the daily scan).
    Needs KITE_API_KEY / KITE_API_SECRET (the tracker's own Kite app), KITE_USER_ID,
    KITE_PASSWORD and KITE_TOTP_SECRET in the environment. No-op when today's token
    still works. Exit 2 on failure.
    """
    from momentum import kite_auth, live

    try:
        out = kite_auth.login(force=force)
    except live.KiteError as exc:
        typer.secho(f"  kite-login failed: {exc}", fg="red")
        raise typer.Exit(2) from exc
    verb = "already valid" if out["status"] == "valid" else "logged in"
    typer.secho(f"  Kite {verb} for {out.get('user')}", fg="green")


@app.command("serve")
def serve_cmd(
    host: str | None = typer.Option(None, "--host"),
    port: int | None = typer.Option(None, "--port"),
) -> None:
    """Run the web app (serves /api and the built frontend)."""
    import uvicorn

    from app.config import get_settings

    s = get_settings()
    uvicorn.run(
        "app.main:app", host=host or s.host, port=port or s.port, log_level="info"
    )


if __name__ == "__main__":
    app()

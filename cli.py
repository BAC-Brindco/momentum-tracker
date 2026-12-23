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


@app.command("factors")
def factors_cmd(
    date: str | None = typer.Option(None, "--date", help="YYYY-MM-DD; default = latest in mkt.eod"),
    symbol: str = typer.Option("", "--symbol", help="print one name's exposures"),
    dry_run: bool = typer.Option(False, "--dry-run", help="compute but do not persist"),
    backfill: int = typer.Option(0, "--backfill", help="compute and store the last N sessions"),
) -> None:
    """Style factor exposures (TLTS / MAC3-style z-scores) for the gated universe.

    Runs after recompute-scan and before build-cache, so the Snapshot pages the cache
    builds carry today's exposures. Fundamentals come from the screener pipeline's
    Supabase; if it is unreachable the price factors still compute. Exit 2 on failure.
    """
    from momentum import factors as fx

    d = dt.date.fromisoformat(date) if date else None
    if backfill:
        # Price factors get a history; the statement factors (value, growth, ...) stay
        # NULL before the latest session -- the Screener snapshot is today's.
        def progress(day, meta):
            typer.echo(f"  {day}  {meta['names']} names")
        try:
            out = fx.backfill(backfill, upto=d, on_date=progress)
        except Exception as exc:  # noqa: BLE001
            typer.secho(f"factor backfill failed: {type(exc).__name__}: {exc}", fg="red")
            raise typer.Exit(2) from exc
        typer.secho(f"  backfilled {out['dates']} sessions, {out['from']} to {out['to']}", fg="green")
        return
    try:
        res = fx.compute(d)
        n = 0 if dry_run else fx.persist(res)
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"factors failed: {type(exc).__name__}: {exc}", fg="red")
        raise typer.Exit(2) from exc

    m = res["meta"]
    typer.secho(f"FACTORS {res['trade_date']}   vs {m['market']}", bold=True)
    typer.echo(f"  names        : {m['names']} ({m['with_fundamentals']} with fundamentals, "
               f"as of {m['fundamentals_as_of'] or 'n/a'})")
    if m["fundamentals_reason"]:
        typer.secho(f"  fundamentals : {m['fundamentals_reason']}", fg="yellow")
    if not m["lt_reversal_available"]:
        typer.secho("  lt reversal  : NULL -- mkt.eod holds under five years", fg="yellow")
    for key, label, *_ in fx.FACTORS:
        vals = [r[f"f_{key}"] for r in res["rows"] if r[f"f_{key}"] is not None]
        typer.echo(f"  {label:<20}{len(vals) / max(len(res['rows']), 1):>6.0%} covered")
    if symbol:
        from momentum import loader
        meta = {r["isin"]: r for r in loader.gated_universe(res["trade_date"]).to_dicts()}
        isin = next((i for i, r in meta.items() if r["symbol"] == symbol.upper()), None)
        row = next((r for r in res["rows"] if r["isin"] == isin), None)
        if row is None:
            typer.secho(f"  {symbol} is not in the gated universe", fg="yellow")
        else:
            typer.echo(f"\n  {symbol.upper()}  peers: {row['peer_group']}")
            for key, label, *_ in fx.FACTORS:
                v = row[f"f_{key}"]
                typer.echo(f"    {label:<20}{'n/a' if v is None else f'{v:+.2f}':>7}")
    typer.secho("  DRY RUN -- nothing written" if dry_run else f"  wrote {n} rows",
                fg="yellow" if dry_run else "green")


@app.command("options")
def options_cmd(
    band: float | None = typer.Option(
        None, "--band",
        help="Quote only strikes within this fraction of spot (the intraday refresh); "
             "omit for every strike (the EOD sweep)"),
    intraday: bool = typer.Option(
        False, "--intraday",
        help="Band-limited refresh with the configured intraday band (options_intraday_band)"),
    names: str | None = typer.Option(None, "--names", help="Comma-separated underlyings, for a test run"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Compute and print, store nothing"),
) -> None:
    """Sweep every NSE F&O chain from Kite and store the day's options summary.

    Near + next expiry per underlying: implied vol and its percentile, expected move,
    25-delta skew, PCR, max pain, OI walls, the futures OI build-up read and the
    term-structure event flag. Exit 0 stored, 1 partial (under 90% quoted), 2 no Kite.
    """
    from app.config import get_settings
    from momentum import live
    from momentum import options as opt_mod

    s = get_settings()
    if intraday and band is None:
        band = s.options_intraday_band
    try:
        res = opt_mod.run(s, band=band, names=[n.strip().upper() for n in names.split(",")] if names else None,
                          persist_rows=not dry_run)
    except live.KiteError as exc:
        typer.echo(f"no Kite: {exc}")
        raise typer.Exit(code=2)
    m = res["meta"]
    typer.echo(f"{m['trade_date']}  names={m['names']}  quoted={m['quoted']}/{m['requested']}  "
               f"strikes={res['strike_rows']}  fetch={m['fetch_ms']} ms  band={band}  "
               f"intraday={m['intraday']}  prev={m['prev_session']}  {'DRY RUN' if dry_run else 'stored'}")
    counts: dict[str, int] = {}
    for r in res["rows"]:
        counts[r["buildup"] or "n/a"] = counts.get(r["buildup"] or "n/a", 0) + 1
    typer.echo("build-up: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    flagged = [r for r in res["rows"] if r["event_flag"]]
    if flagged:
        typer.echo("event flags: " + ", ".join(
            f"{r['name']} {100 * r['event_move_pct']:.1f}%" for r in
            sorted(flagged, key=lambda x: -(x["event_move_pct"] or 0))[:15]))
    if names:
        for r in res["rows"]:
            typer.echo(f"  {r['name']:<14} spot {r['spot']}  IV {r['near_atm_iv']}  "
                       f"move {r['near_move_pct']}  rr25 {r['near_rr25']}  pcr {r['near_pcr_oi']}  "
                       f"pain {r['near_max_pain']}  walls {r['near_put_wall']}/{r['near_call_wall']}  "
                       f"{r['buildup']}  fwd={r['near_forward_source']}  quoted {r['quoted']}/{r['requested']}")
    if m["requested"] and m["quoted"] < 0.9 * m["requested"]:
        raise typer.Exit(code=1)


@app.command("options-show")
def options_show_cmd(name: str = typer.Argument(..., help="RELIANCE, NIFTY, or an ISIN")) -> None:
    """Print one underlying's live chain summary (what /api/options/{name} serves)."""
    from app.config import get_settings
    from momentum import options as opt_mod

    s = get_settings()
    resolved = opt_mod.resolve_name(name, s)
    if not resolved:
        typer.echo(f"{name}: no listed NSE options")
        raise typer.Exit(code=1)
    c = opt_mod.live_chain(resolved, s)
    typer.echo(f"{c['name']} ({c['kind']}, lot {c['lot']})  spot {c['spot']['ltp']} "
               f"({(c['spot']['chg_pct'] or 0) * 100:+.2f}%)  market {c['market']}  "
               f"quoted {c['quoted']}/{c['requested']}  {c['fetch_ms']} ms")
    typer.echo(f"futures OI {c['fut_oi_total']} (prev {c['fut_oi_prev_total']}, "
               f"{c['fut_oi_chg_pct']})  px {c['fut_px_chg_pct']}  -> {c['buildup']}")
    for e in c["expiries"]:
        typer.echo(f"  {e['expiry']} dte {e['dte']}  F {e['forward']} ({e['forward_source']})  "
                   f"ATM {e['atm_strike']} IV {e['atm_iv']}  straddle {e['straddle']} "
                   f"({e['straddle_pct']})  move {e['move_pct']} / 1d {e['move_1d_pct']}  "
                   f"rr25 {e['rr25']}  pcr {e['pcr_oi']}  pain {e['max_pain']}  "
                   f"walls P{e['put_wall']} C{e['call_wall']}  iv solved {e['n_iv']}/{2 * e['n_strikes']}")
    t = c["term"]
    typer.echo(f"term: near {t['iv_near']} next {t['iv_next']} slope {t['slope']}  "
               f"base {t['base_iv']}  event {t['event_move_pct']} ({t['event_window']}) flag={t['event_flag']}")


@app.command("news-aliases")
def news_aliases_cmd(
    xlsx: Path = typer.Option(Path(r"Z:\India_Equities_Screener_Classification.xlsx"), "--xlsx",
                              help="classification workbook with company names"),
    show: str = typer.Option("", "--show", help="print one symbol's aliases"),
) -> None:
    """Rebuild data/news_aliases.csv: company names -> ISIN, for matching GDELT articles.

    Runs HERE, not on the runner: the workbook is a local file. Commit the CSV; the
    hourly news job reads it from the checkout.
    """
    from momentum import news

    companies = news.companies_from_sources(xlsx if xlsx.exists() else None)
    rows = news.build_aliases(companies, news.read_manual())
    news.write_aliases(rows)
    per = {r["isin"] for r in rows}
    singles = sum(1 for r in rows if r["india_only"])
    typer.secho(f"wrote {len(rows)} aliases for {len(per)} of {len(companies)} companies "
                f"({singles} India-context only) -> {news.ALIASES_CSV}", fg="green")
    if not xlsx.exists():
        typer.secho(f"  workbook not found at {xlsx}: Kite names only", fg="yellow")
    if show:
        for r in rows:
            if r["symbol"] == show.upper():
                typer.echo(f"  {r['alias']:<40}{r['kind']:<8}{'india-only' if r['india_only'] else ''}")


@app.command("news-ingest")
def news_ingest_cmd(
    hours: int = typer.Option(0, "--hours", help="window to (re)check; default news_lookback_hours"),
    days: int = typer.Option(0, "--days", help="backfill window in days (overrides --hours)"),
    feeds: str = typer.Option("en,tr", "--feeds", help="en = English GKG, tr = translated GKG"),
    workers: int = typer.Option(8, "--workers"),
) -> None:
    """Fetch GDELT GKG files not yet processed, match articles to ISINs, store them.

    Idempotent: a slot already stored is skipped, so the hourly job and a backfill can
    overlap safely. Exit 2 when every file in the run failed (the feed or the DB is down).
    """
    from momentum import news

    def progress(t: dict) -> None:
        typer.echo(f"  through {t['upto']:%Y-%m-%d %H:%M}Z  ok={t.get('ok', 0)} "
                   f"missing={t.get('missing', 0)} error={t.get('error', 0)} matched={t.get('matched', 0)}")

    try:
        out = news.ingest(hours=hours or None, days=days or None,
                          feeds=tuple(f.strip() for f in feeds.split(",") if f.strip()),
                          workers=workers, on_batch=progress)
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"news ingest failed: {type(exc).__name__}: {exc}", fg="red")
        raise typer.Exit(2) from exc
    typer.secho(f"NEWS {out['from']:%Y-%m-%d %H:%M} -> {out['to']:%Y-%m-%d %H:%M} UTC", bold=True)
    typer.echo(f"  files {out['files']}: ok {out.get('ok', 0)}, missing {out.get('missing', 0)}, "
               f"pending {out.get('pending', 0)}, error {out.get('error', 0)}")
    typer.echo(f"  articles read {out.get('articles', 0):,}, matched rows {out.get('matched', 0):,}, "
               f"pruned {out['pruned']:,}")
    if out["files"] and out.get("error", 0) == out["files"]:
        raise typer.Exit(2)


@app.command("news-calibrate")
def news_calibrate_cmd(days: int = typer.Option(60, "--days")) -> None:
    """Tone distribution of matched articles, to set NEWS_POS_TONE / NEWS_NEG_TONE."""
    from momentum import news

    c = news.calibrate(days)
    typer.secho(f"NEWS TONE over {days}d: {c['n']:,} matched articles, mean {c['mean'] or 0:+.2f}",
                bold=True)
    for k, v in c["quantiles"].items():
        typer.echo(f"  {k}  {v:+.2f}")
    cur = c["current"]
    if cur["pos_share"] is not None:
        typer.echo(f"  current cut-offs pos >= {cur['pos_tone']:+.2f} ({cur['pos_share']:.0%}), "
                   f"neg <= {cur['neg_tone']:+.2f} ({cur['neg_share']:.0%})")


@app.command("news")
def news_cmd(symbol: str = typer.Argument(...), n: int = typer.Option(15, "-n")) -> None:
    """One name's news summary and latest headlines."""
    from app.db import fetch_one
    from momentum import news

    r = fetch_one("SELECT isin FROM mkt.security_master WHERE symbol = %s", (symbol.upper(),))
    if not r:
        typer.secho(f"unknown symbol {symbol}", fg="red")
        raise typer.Exit(1)
    b = news.for_isin(r["isin"], headlines=n)
    if not b["available"]:
        typer.secho("no news ingested yet -- run `cli.py news-ingest`", fg="yellow")
        raise typer.Exit(1)
    sm = b["summary"]
    typer.secho(f"{symbol.upper()}  today {sm['today']} (+{sm['today_pos']}/-{sm['today_neg']})  "
                f"7d {sm['last_7d']}  normal {sm['baseline_daily']}/day  heat {sm['heat']}  "
                f"sentiment 7d {sm['sentiment_7d']}", bold=True)
    for h in b["headlines"]:
        mark = {1: "+", -1: "-", 0: " "}[h["label"]]
        typer.echo(f"  {mark} {h['seen_at'][:16]}  {h['source'][:22]:<22} {h['title'][:100]}")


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


@app.command("kite-backfill")
def kite_backfill_cmd(
    since: str = typer.Option("", "--since", help="YYYY-MM-DD; default = kite_history_start"),
    target: str = typer.Option("default", help="default (DATABASE_URL), cloud (PUBLISH_DSN), or both"),
    symbols: str = typer.Option("", help="comma-separated symbols only (a trial run)"),
) -> None:
    """Extend every series back to --since. Insert-only: rows already stored are never
    touched (unlike kite-sync --full). Needs today's Kite token. Exit 1 if any failed.
    """
    from app.config import get_settings
    from momentum import kite_data

    s = get_settings()
    d = dt.date.fromisoformat(since) if since else s.kite_history_start
    targets = ["default", "cloud"] if target == "both" else [target]
    out = kite_data.backfill_history(
        targets, s, d,
        symbols=[x.strip().upper() for x in symbols.split(",") if x.strip()] or None,
    )
    typer.secho(
        f"  backfill from {d}: {out['extended']} of {out['instruments']} extended, "
        f"{out['rows']} rows; {out['none_earlier']} listed later, "
        f"{out['basis_mismatch']} skipped on an adjustment mismatch, "
        f"{out['errors']} errors in {out['secs']}s",
        fg="green" if not out["errors"] else "yellow",
    )
    if out["errors"]:
        raise typer.Exit(1)


@app.command("kite-login")
def kite_login_cmd(
    force: bool = typer.Option(False, "--force", help="log in even if today's token still works"),
    email: bool = typer.Option(True, "--email/--no-email"),
) -> None:
    """Log in to Kite with TOTP and store today's token in momentum.kite_session.

    Runs in GitHub Actions (the "Kite login" workflow, and first in the daily scan).
    Needs KITE_API_KEY / KITE_API_SECRET (the tracker's own Kite app), KITE_USER_ID,
    KITE_PASSWORD and KITE_TOTP_SECRET in the environment. No-op when today's token
    still works. Exit 2 on failure.
    """
    from momentum import kite_auth, live

    from momentum import notify

    try:
        out = kite_auth.login(force=force)
    except live.KiteError as exc:
        typer.secho(f"  kite-login failed: {exc}", fg="red")
        # A breaker refusal is not news: the failures that opened it were emailed.
        if email and "breaker open" not in str(exc):
            notify.send(
                "Kite login", "FAILED",
                "The Kite login failed, so there is no token for today: live quotes, the "
                "live scan and kite-sync all stop until it works.",
                [f"Error: {exc}",
                 "If 2FA was refused, set the repo variable KITE_AUTOLOGIN=off before "
                 "anything retries: Zerodha locks the account after a few bad codes."])
        raise typer.Exit(2) from exc
    verb = "already valid" if out["status"] == "valid" else "logged in"
    typer.secho(f"  Kite {verb} for {out.get('user')}", fg="green")
    if out["status"] == "logged_in" and email:
        backup = notify.is_backup()
        notify.send(
            "Kite login", "BACKUP RAN" if backup else "LOGGED IN",
            f"Today's Kite token is stored for {out.get('user')}."
            + (" The primary trigger had not logged in, so the backup did." if backup else ""))


@app.command("live-scan")
def live_scan_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="compute but do not store or email"),
    email: bool = typer.Option(True, "--email/--no-email"),
    skip_if_recent: int = typer.Option(
        0, "--skip-if-recent",
        help="minutes: do nothing if a live run finished this recently (backup triggers)"),
) -> None:
    """Intraday re-scan on Kite's forming bar -> momentum.live_scan (provisional).

    Emails when names enter or leave the provisional shortlist, and on failure.
    Exit 0 = ran, or skipped because the market is closed; 2 = failed.
    """
    from momentum import intraday, notify

    if skip_if_recent and intraday.ran_recently(skip_if_recent):
        typer.echo(f"  a live run finished in the last {skip_if_recent} min; backup not needed")
        return
    today = dt.datetime.now(intraday.IST).date()
    first_backup = notify.is_backup() and not dry_run and intraday.backups_today(today) == 0
    was = intraday.last_status(today)
    r = intraday.run(persist=not dry_run)
    if r["status"] == "skipped":
        typer.secho(f"  skipped: {r['error']}", fg="yellow")
        return
    if r["status"] == "failed":
        typer.secho(f"  live scan failed: {r['error']}", fg="red")
        if was == "failed" and not dry_run:
            # Already reported this session. Exit 0, so the workflow's catch-all
            # failure step does not email it again either.
            typer.echo("  (this failure was already emailed; not repeating)")
            return
        if email and not dry_run:
            notify.send(
                "Live scan", "FAILED",
                "The intraday re-scan failed. The dashboard keeps the last good run. "
                "Further failures today are not emailed; you get one when it recovers.",
                [f"Error: {r['error']}",
                 f"Session {r['session_date']}, closed panel {r['base_date']}"])
        raise typer.Exit(2)

    n = len(r["candidates"])
    typer.secho(
        f"  {r['session_date']} on {r['base_date']} closes: {n} candidates, "
        f"{r['quoted']} quoted, {r['unquoted']} unquoted, {len(r['held_out'])} held out, "
        f"{r['secs']}s", fg="green")
    typer.echo(f"  vs {r['compared_to']}: +{r['added']}  -{r['dropped']}")
    for c in r["candidates"][:15]:
        typer.echo(f"    #{c['rank']:<3}{c['symbol']:<13}conv {c['conviction']:<5}"
                   f"{R}{c['close']:>10,.2f}  {','.join(c['signals'])}")
    if was == "failed" and email and not dry_run:
        notify.send("Live scan", "RECOVERED", f"The live scan works again: "
                    f"{len(r['candidates'])} provisional candidates.")
    if first_backup and email:
        notify.send(
            "Live scan", "BACKUP RAN",
            "The GitHub backup schedule ran a live scan because none had run in the last "
            f"{skip_if_recent or '?'} minutes: the cron-job.org trigger looks stopped. "
            "Backup runs are hourly, so the list refreshes less often until it is fixed.",
            [f"{len(r['candidates'])} provisional candidates. One of these emails a day."])
    if dry_run or not email or not (r["added"] or r["dropped"]):
        return
    added = set(r["added"])
    table = [[("NEW " if c["symbol"] in added else "") + f"#{c['rank']}", c["symbol"],
              c["sector"] or "-", f"{c['conviction']:.2f}", f"{c['close']:,.2f}",
              f"{c['stop']:,.2f}" if c["stop"] else "-", ",".join(c["signals"])]
             for c in r["candidates"]]
    notify.send(
        "Live scan", "SHORTLIST CHANGED",
        f"Provisional shortlist at {dt.datetime.now(intraday.IST):%H:%M} IST: {n} names. "
        f"Entered: {', '.join(r['added']) or 'none'}. "
        f"Left: {', '.join(r['dropped']) or 'none'}.",
        [f"Compared to {r['compared_to']}.",
         f"{r['quoted']} names quoted live. {r['unquoted']} unquoted and "
         f"{len(r['held_out'])} held out (possible ex-date today) are not in this run.",
         "Provisional: today's bar is still forming, and volume is volume so far. "
         "The official list is the 16:30 IST scan."],
        table=table, table_head=["Rank", "Symbol", "Sector", "Conv", "Last", "Stop", "Signals"],
    )


@app.command("scan-done-today")
def scan_done_today_cmd() -> None:
    """Exit 0 if today's official scan is already stored, 1 if not.

    The first step of every daily-scan run, so a backup trigger that fires after the
    primary succeeded stops before the 25-minute kite-sync.
    """
    from app.db import fetch_one
    from momentum import intraday

    today = dt.datetime.now(intraday.IST).date()
    r = fetch_one("SELECT 1 AS x FROM momentum.scan_run WHERE trade_date = %s "
                  "AND status = 'success'", (today,))
    if r:
        typer.echo(f"  the official scan for {today} is already stored")
        raise typer.Exit(0)
    # GitHub delays scheduled backups by hours: the 19:00 IST backup has fired at
    # 01:28 IST the NEXT day, when "today" no longer matches the scan the primary
    # stored hours earlier -- and each such miss re-ran the 26-minute kite-sync for
    # nothing (2026-12-21/22, ~80 billed min/day, exhausted the Actions budget).
    # A scan that succeeded in the last 12 hours covers any backup of that day;
    # the next day's 16:30 primary is ~23 hours later, so it still runs.
    r = fetch_one("SELECT trade_date FROM momentum.scan_run WHERE status = 'success' "
                  "AND finished_at > now() - interval '12 hours' "
                  "ORDER BY finished_at DESC LIMIT 1")
    if r:
        typer.echo(f"  the official scan for {r['trade_date']} finished within 12 hours;"
                   " this is a late backup")
        raise typer.Exit(0)
    typer.echo(f"  no official scan for {today} yet")
    raise typer.Exit(1)


@app.command("notify-eod")
def notify_eod_cmd(
    fresh_code: int = typer.Option(0, "--fresh-code", help="check-fresh's exit code"),
    scan_ok: bool = typer.Option(True, "--scan-ok/--scan-failed"),
) -> None:
    """Email the outcome of the 16:30 official scan, with a digest of today's live runs."""
    from momentum import churn, intraday, notify

    today = dt.datetime.now(intraday.IST).date()
    digest: list[str] = []
    try:
        d = intraday.day_summary(today)
        if d["runs"]:
            digest.append(f"Live scans today: {d['runs']} runs, {d['ok']} ok, "
                          f"{len(d['failed'])} failed, {len(d['changes'])} changed the list.")
            for x in d["changes"]:
                digest.append(f"{x['run_at'].astimezone(intraday.IST):%H:%M}  "
                              f"+{','.join(x['added']) or '-'}  -{','.join(x['dropped']) or '-'}")
            for x in d["failed"][:5]:
                digest.append(f"{x['run_at'].astimezone(intraday.IST):%H:%M}  FAILED  "
                              f"{(x['error'] or '')[:160]}")
        else:
            digest.append("Live scans today: none ran. Check the cron-job.org jobs.")
    except Exception as exc:  # noqa: BLE001 -- a missing live_scan must not block this
        digest.append(f"Live-scan digest unavailable: {exc}")

    backup = notify.is_backup()
    if not scan_ok:
        notify.send("Daily scan", "FAILED", "The 16:30 official scan failed. The dashboard "
                    "still shows the previous official list.", digest)
        return
    if fresh_code == 1:
        if backup:
            return  # the primary already built it; a no-op backup is not news
        notify.send("Daily scan", "NO CHANGE", "The closed panel did not advance, so the "
                    "stored official scan already covers it (a holiday, or already built).",
                    digest)
        return

    w = churn.whats_new(None)
    tag = " The primary trigger had not run, so this was the backup." if backup else ""
    if not w.get("available"):
        notify.send("Daily scan", "BACKUP RAN" if backup else "OFFICIAL LIST",
                    f"Scan built. {w.get('reason')}{tag}", digest)
        return
    c = w["counts"]
    rows = [["NEW #" + str(r["rank"]), r["symbol"], r.get("sector") or "-",
             f"{r['conviction']}", f"{r['entry_ref']:,.2f}", f"{r['stop']:,.2f}",
             r["shares"], ",".join(r["signals"])] for r in w["new_entries"]]
    rows += [[f"#{r['rank']}", r["symbol"], "", f"{r['conviction']}", "", "", "",
              f"day {r['days_on_list']} on list"]
             for r in sorted(w["carried"], key=lambda x: x["rank"])]
    notify.send(
        "Daily scan", "BACKUP RAN" if backup else "OFFICIAL LIST",
        f"Official shortlist for {w['as_of']} (vs {w['compared_to']}): {c['candidates']} "
        f"names, {c['new']} new, {c['carried']} carried, {c['dropped']} dropped.{tag}",
        [f"Dropped: {', '.join(r['symbol'] for r in w['dropped']) or 'none'}", *digest],
        table=rows,
        table_head=["Rank", "Symbol", "Sector", "Conv", "Entry", "Stop", "Shares", "Signals"],
    )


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

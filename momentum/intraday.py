"""The intraday re-scan: the EOD scan re-run during market hours on Kite's forming bar.

WHAT IT IS
----------
Every ~15 minutes between 09:30 and 15:30 IST (the "Live scan" workflow, triggered by
cron-job.org), this takes the closed panel in mkt.eod, appends today's bar from a
Kite /quote snapshot of the whole gated universe -- open, high, low, last price as
the close, volume so far -- and runs scan.run() over it unchanged. Same gate, same
features, same signals, same sizing. The result is a PROVISIONAL shortlist: "if the
session closed at this price, this is what the 16:30 scan would say".

WHAT IT IS NOT
--------------
It is not the official list. Nothing here writes scan_run / candidate / signal_hit;
it writes momentum.live_scan only (migration 012). The official shortlist is still
the 16:30 IST scan on closed bars, and the dashboard shows the two separately.

DELIBERATE CHOICES, EACH OF WHICH CHANGES WHAT FIRES
----------------------------------------------------
* Volume is today's volume SO FAR, not projected to a full session. At 11:00 a name
  has perhaps a third of its day's volume, so a volume-confirmed breakout fires
  later intraday than it would at the close. That is the conservative direction: a
  projection would fire volume signals on a guess about the afternoon.
* The gate and ADV are last night's. Liquidity does not change within a session in
  any way that matters to a 20-day average.
* A name whose Kite previous close disagrees with our last adjusted close by more
  than LIVE_BASE_TOL (8%) is HELD OUT, not scanned: that disagreement means a corporate
  action goes ex today (or Kite re-adjusted), and appending a raw price to a
  history on the old basis would read a split as a crash. kite-sync re-adjusts it
  tonight. 8% and not tighter: the stored close is the last traded price while
  Kite's quote carries NSE's official closing price, and on 2026-09-29 those two
  differed by up to 3% on 64 of 1,616 names with no corporate action anywhere.
* A name Kite gives no quote for, or that has not traded today, is left out
  of this run rather than scanned on yesterday's bar. Mixing today's bars with
  yesterday's in one RS ranking would compare names across two different days.
* India VIX is last night's close (regime reads mkt.index_daily at or before today).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time

import polars as pl
import structlog
from psycopg.types.json import Jsonb

from app.config import Settings, get_settings
from app.db import connection, fetch_all, fetch_one

from . import live, loader
from . import scan as scan_mod

log = structlog.get_logger(__name__)

IST = live.IST
QUOTE_BATCH = 500          # Kite's /quote maximum per request
QUOTE_PAUSE = 1.1          # Kite rate-limits /quote to about one request a second
LIVE_BASE_TOL = 0.08       # prev-close disagreement that means "ex-date today" (see below)
MIN_FRESH_SHARE = 0.5      # share of quotes that must be from today to call it a session
# Median |Kite previous close / our last close - 1| above which the closed panel is NOT
# the previous session. Measured 2026-10-22: a normal day sits at 0.00-0.25% (last
# traded vs official close); one missing session is >= 1.07% on the quietest day since
# September; four missing (10-16..10-21, a failed kite-sync) ~2.4%.
PANEL_GAP_TOL = 0.006
MIN_GAP_SAMPLE = 30        # a median of a handful of names says nothing; the universe is ~1,400


class NoSession(RuntimeError):
    """Kite's quotes are not from today: before the open, a holiday, a weekend."""


class PanelBehind(RuntimeError):
    """mkt.eod stops sessions before yesterday, so today's bar has nothing to sit on.

    Before this existed (found 2026-10-22) the live scan stitched today's quote onto
    a week-old close and reported success: the gap read as ONE session in every
    one-day signal, and 219 names whose week of normal drift exceeded LIVE_BASE_TOL
    were held out as "corporate actions". A failed run is emailed; a quietly wrong
    list is not.
    """


def _bulk_quotes(keys: list[str], s: Settings) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in range(0, len(keys), QUOTE_BATCH):
        if i:
            time.sleep(QUOTE_PAUSE)
        chunk = keys[i:i + QUOTE_BATCH]
        out.update(live._call("/quote", s, params=[("i", k) for k in chunk]))
    return out


def _ts_date(v) -> dt.date | None:
    if not v:
        return None
    try:
        return dt.datetime.fromisoformat(str(v)).date()
    except ValueError:
        return None


def snapshot(isins: list[str], s: Settings) -> tuple[dict[str, dict], dict | None]:
    """Kite quotes for the given ISINs, keyed by ISIN, plus the benchmark's quote."""
    rows = fetch_all(
        "SELECT isin, tradingsymbol FROM mkt.instrument WHERE isin = ANY(%s)",
        (isins,), settings=s,
    )
    by_key = {f"NSE:{r['tradingsymbol']}": r["isin"] for r in rows if r["tradingsymbol"]}
    bench_key = f"NSE:{s.benchmark_index_key or s.benchmark}"
    data = _bulk_quotes(sorted(by_key) + [bench_key], s)
    quotes = {by_key[k]: q for k, q in data.items() if k in by_key}
    return quotes, data.get(bench_key)


def _bar(q: dict, day: dt.date) -> dict | None:
    """Today's forming bar from one Kite quote, or None if it has not traded today."""
    ltp = q.get("last_price")
    ohlc = q.get("ohlc") or {}
    if not ltp or not ohlc.get("open"):
        return None
    if _ts_date(q.get("last_trade_time")) != day:
        return None
    hi = max(ohlc.get("high") or ltp, ltp)
    lo = min(ohlc.get("low") or ltp, ltp)
    uc, lc = q.get("upper_circuit_limit"), q.get("lower_circuit_limit")
    return {
        "trade_date": day, "open": float(ohlc["open"]), "high": float(hi),
        "low": float(lo), "close": float(ltp), "volume": float(q.get("volume") or 0),
        "circuit_flag": bool((uc and ltp >= uc) or (lc and ltp <= lc)),
    }


def make_overlay(quotes: dict[str, dict], bench_q: dict | None, day: dt.date,
                 base_date: dt.date, stats: dict):
    """The scan.run overlay: append today's bar per quoted ISIN, drop the rest."""

    def overlay(bars: pl.DataFrame, bench: pl.DataFrame):
        last = (bars.filter(pl.col("trade_date") == base_date)
                    .select("isin", "close").to_dicts())
        base_close = {r["isin"]: r["close"] for r in last}
        new_rows, held, fresh, gaps = [], [], 0, []
        for isin, q in quotes.items():
            if _ts_date(q.get("last_trade_time")) == day:
                fresh += 1
            b = _bar(q, day)
            if b is None or isin not in base_close:
                continue
            prev = (q.get("ohlc") or {}).get("close")
            bc = base_close[isin]
            if prev and bc:
                gaps.append(abs(prev / bc - 1))
            if prev and bc and abs(prev / bc - 1) > LIVE_BASE_TOL:
                held.append(isin)
                continue
            new_rows.append({"isin": isin, **b})
        if fresh < MIN_FRESH_SHARE * max(len(quotes), 1):
            raise NoSession(
                f"only {fresh} of {len(quotes)} quotes traded on {day}: market closed "
                "or not open yet"
            )
        if len(gaps) >= MIN_GAP_SAMPLE:
            med = sorted(gaps)[len(gaps) // 2]
            if med > PANEL_GAP_TOL:
                raise PanelBehind(
                    f"the closed panel ends {base_date}, but Kite's previous closes differ "
                    f"from it by a median {med:.2%} across {len(gaps)} names: sessions "
                    "between are missing (has kite-sync failed?). Not scanning on a gap."
                )
        keep ={r["isin"] for r in new_rows}
        stats.update(quoted=len(keep), unquoted=len(base_close) - len(keep) - len(held),
                     held_out=held)
        # vertical_relaxed: the stored circuit_flag is often all-null (dtype Null),
        # and today's bar carries real booleans.
        parts = [bars.filter(pl.col("isin").is_in(list(keep)))]
        if new_rows:
            parts.append(pl.DataFrame(new_rows).select(bars.columns))
        out = pl.concat(parts, how="vertical_relaxed").sort(["isin", "trade_date"])

        if bench_q and bench_q.get("last_price") and bench.height:
            o = bench_q.get("ohlc") or {}
            ltp = float(bench_q["last_price"])
            row = {c: None for c in bench.columns}
            row.update(trade_date=day, close=ltp,
                       open=float(o.get("open") or ltp),
                       high=float(max(o.get("high") or ltp, ltp)),
                       low=float(min(o.get("low") or ltp, ltp)))
            bench = pl.concat([bench, pl.DataFrame([row]).select(bench.columns)],
                              how="vertical_relaxed")
        return day, out, bench

    return overlay


# --------------------------------------------------------------------- compare
def _compact(c: dict) -> dict:
    keys = ("rank", "isin", "symbol", "sector", "conviction", "signals", "close", "entry_ref",
            "stop", "shares", "rs_pctile", "trader_sheet")
    return {k: c.get(k) for k in keys}


def previous_list(session: dt.date, base_date: dt.date,
                  s: Settings) -> tuple[list[str], str]:
    """The list to diff against: the last good live run today, else the official
    list for base_date."""
    r = fetch_one(
        "SELECT run_id, candidates FROM momentum.live_scan WHERE session_date = %s "
        "AND status = 'success' ORDER BY run_at DESC LIMIT 1",
        (session,), settings=s,
    )
    if r:
        return [c["symbol"] for c in r["candidates"]], f"live run {r['run_id']}"
    rows = fetch_all(
        "SELECT symbol FROM momentum.candidate WHERE trade_date = %s ORDER BY rank",
        (base_date,), settings=s,
    )
    return [x["symbol"] for x in rows], f"official {base_date}"


def _record(row: dict, s: Settings) -> int:
    with connection(s, writable=True) as c, c.cursor() as cur:
        cur.execute(
            """
            INSERT INTO momentum.live_scan (session_date, base_date, status, quoted,
                unquoted, held_out, regime, candidates, added, dropped, compared_to,
                error, secs, trigger)
            VALUES (%(session_date)s, %(base_date)s, %(status)s, %(quoted)s,
                %(unquoted)s, %(held_out)s, %(regime)s, %(candidates)s, %(added)s,
                %(dropped)s, %(compared_to)s, %(error)s, %(secs)s, %(trigger)s)
            RETURNING run_id
            """,
            {**row, "regime": Jsonb(row.get("regime")) if row.get("regime") else None,
             "candidates": Jsonb(row.get("candidates") or []),
             "trigger": os.environ.get("GITHUB_EVENT_NAME") or "local"},
        )
        return cur.fetchone()["run_id"]


# ------------------------------------------------------------------------ run
def run(settings: Settings | None = None, persist: bool = True) -> dict:
    """One intraday re-scan. Returns a dict with status success / skipped / failed."""
    s = settings or get_settings()
    t0 = time.monotonic()
    day = dt.datetime.now(IST).date()
    base = loader.latest_trade_date(s)
    row = {"session_date": day, "base_date": base or day, "status": "failed",
           "quoted": None, "unquoted": None, "held_out": [], "regime": None,
           "candidates": [], "added": [], "dropped": [], "compared_to": None,
           "error": None, "secs": None}
    try:
        if base is None:
            raise RuntimeError("mkt.eod is empty")
        if base >= day:
            row.update(status="skipped", error=f"the closed panel already has {base}; "
                       "the official scan covers today")
            return _finish(row, t0, s, persist)

        isins = loader.gated_universe(base, s)["isin"].to_list()
        quotes, bench_q = snapshot(isins, s)
        stats: dict = {}
        res = scan_mod.run(base, s, persist=False,
                           overlay=make_overlay(quotes, bench_q, day, base, stats))
        cands = [_compact(c) for c in res["candidates"]]
        prev, against = previous_list(day, base, s)
        now_syms = [c["symbol"] for c in cands]
        row.update(
            status="success", quoted=stats.get("quoted"), unquoted=stats.get("unquoted"),
            held_out=[str(x) for x in stats.get("held_out", [])],
            regime=json.loads(json.dumps(res["regime"].to_api(), default=str)),
            candidates=json.loads(json.dumps(cands, default=float)),
            added=[x for x in now_syms if x not in prev],
            dropped=[x for x in prev if x not in now_syms],
            compared_to=against,
        )
    except NoSession as exc:
        row.update(status="skipped", error=str(exc))
    except Exception as exc:  # noqa: BLE001 -- recorded, emailed, and exit 2 in the CLI
        row.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        log.exception("live_scan_failed")
    return _finish(row, t0, s, persist)


def _finish(row: dict, t0: float, s: Settings, persist: bool) -> dict:
    row["secs"] = round(time.monotonic() - t0, 1)
    # Skips are not stored: before the open and after the close they would be most
    # of the table, and they carry nothing the next run needs.
    if persist and row["status"] != "skipped":
        try:
            row["run_id"] = _record(row, s)
        except Exception as exc:  # noqa: BLE001
            log.warning("live_scan_record_failed", error=str(exc))
            if row["status"] == "success":
                row.update(status="failed", error=f"could not store the run: {exc}")
    log.info("live_scan_done", status=row["status"], candidates=len(row["candidates"]),
             added=row["added"], dropped=row["dropped"], secs=row["secs"])
    return row


def latest(settings: Settings | None = None) -> dict | None:
    """The newest successful live run, for the dashboard."""
    return fetch_one(
        "SELECT run_id, run_at, session_date, base_date, quoted, unquoted, held_out, "
        "regime, candidates, added, dropped, compared_to, secs FROM momentum.live_scan "
        "WHERE status = 'success' ORDER BY run_at DESC LIMIT 1",
        settings=settings,
    )


def day_summary(day: dt.date, settings: Settings | None = None) -> dict:
    """Every live run of one session, for the end-of-day email."""
    rows = fetch_all(
        "SELECT run_id, run_at, status, added, dropped, error, "
        "jsonb_array_length(candidates) AS n FROM momentum.live_scan "
        "WHERE session_date = %s ORDER BY run_at",
        (day,), settings=settings,
    )
    return {
        "runs": len(rows),
        "ok": sum(r["status"] == "success" for r in rows),
        "failed": [r for r in rows if r["status"] == "failed"],
        "changes": [r for r in rows if r["added"] or r["dropped"]],
        "rows": rows,
    }


def ran_recently(minutes: int, settings: Settings | None = None) -> bool:
    """A live run finished in the last `minutes` -- the primary trigger is alive, so a
    backup run has nothing to do."""
    r = fetch_one(
        "SELECT 1 AS x FROM momentum.live_scan WHERE run_at > now() - make_interval(mins => %s) "
        "LIMIT 1", (minutes,), settings=settings,
    )
    return bool(r)


def backups_today(day: dt.date, settings: Settings | None = None) -> int:
    r = fetch_one(
        "SELECT count(*) AS n FROM momentum.live_scan WHERE session_date = %s "
        "AND trigger = 'schedule'", (day,), settings=settings,
    )
    return int(r["n"]) if r else 0


def last_status(day: dt.date, settings: Settings | None = None) -> str | None:
    """Status of the newest stored live run of the session (skips are not stored)."""
    r = fetch_one(
        "SELECT status FROM momentum.live_scan WHERE session_date = %s "
        "ORDER BY run_at DESC LIMIT 1", (day,), settings=settings,
    )
    return r["status"] if r else None

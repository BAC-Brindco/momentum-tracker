"""Market data from Kite Connect into the tracker's own `mkt` schema.

This replaced the nse_eod_pipeline dependency on 2026-09-28 (see migration 006 for the
why). `cli.py kite-sync` runs it; everything else in the app reads `mkt.*`.

WHAT A SYNC DOES
----------------
1. INSTRUMENTS. Downloads Kite's NSE instrument list and maps each equity to an ISIN.
   Kite's list carries no ISIN, so the map comes from data/isin_seed.csv (a one-time
   snapshot of the pipeline's security master, taken 2026-09-28) and, for a name that
   listed after that, a stable synthetic key ("KT" + Kite token). A series move
   (EQ -> BE and back) arrives as a new Kite token for the same company; it is
   re-pointed onto the same ISIN, so its history stays one series.
2. INDICES. NIFTY 50 (benchmark and trading calendar), INDIA VIX, NIFTY 500.
3. BARS. For every equity: fetch from `overlap` sessions before the last stored bar.
   The overlap is the adjustment check -- Kite back-adjusts a whole history when a
   split or bonus goes ex, so if a refetched close disagrees with the stored one by
   more than `kite_adjust_tol`, that instrument's ENTIRE series is refetched and
   replaced, and the event is recorded. A new instrument gets its full history.

Rate limit: Kite allows 3 historical requests a second. A daily sync is one request
per instrument (~2,800), so ~16 minutes; the first backfill is the same, because one
day-interval request covers up to 2,000 days.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import psycopg
from psycopg.rows import tuple_row
import structlog

from app.config import PROJECT_ROOT, Settings, get_settings

from . import live

log = structlog.get_logger(__name__)

SEED = PROJECT_ROOT / "data" / "isin_seed.csv"
SUFFIXES = {"BE", "BZ", "SM", "ST"}
INDICES = {"NIFTY 50": 256265, "INDIA VIX": 264969, "NIFTY 500": 268041}
# Instruments that are listed as EQ on Kite but are not company shares.
_NOT_EQUITY = re.compile(
    r"\bETF\b|BEES|MUTUAL|\bFUND\b|LIQUID|GILT|\bBOND|\bSGB|NCD|DEBENTURE|INVIT|REIT",
    re.I,
)


# ------------------------------------------------------------------ Kite HTTP
class _Limiter:
    """At most `rate` calls a second across threads."""

    def __init__(self, rate: float) -> None:
        self.gap = 1.0 / rate
        self.lock = threading.Lock()
        self.next = 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next)
            self.next = t + self.gap
        if t > now:
            time.sleep(t - now)


def _headers(s: Settings) -> dict[str, str]:
    key, tok, _src = live.credentials(s)
    if not (key and tok):
        raise live.KiteError("no Kite API key or no valid token for today -- has the Kite login run?")
    return {"X-Kite-Version": "3", "Authorization": f"token {key}:{tok}"}


def _get(url: str, headers: dict[str, str], limiter: _Limiter | None = None,
         raw: bool = False, tries: int = 4) -> Any:
    for attempt in range(tries):
        if limiter:
            limiter.wait()
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=headers), timeout=30
            ) as r:
                body = r.read()
            return body if raw else json.loads(body)
        except urllib.error.HTTPError as e:
            # 429 = rate limited, 5xx = Kite hiccup: back off and retry. 4xx other
            # than 429 (bad token, unknown instrument) will not improve with retries.
            if e.code not in (429, 500, 502, 503, 504) or attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == tries - 1:
                raise
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("unreachable")


def candles(token: int, frm: dt.date, to: dt.date, headers: dict[str, str],
            limiter: _Limiter) -> list[list]:
    """Daily candles [ts, o, h, l, c, v], split/bonus-adjusted by Kite."""
    out: list[list] = []
    start = frm
    while start <= to:
        end = min(to, start + dt.timedelta(days=1999))
        d = _get(
            f"{live.API}/instruments/historical/{token}/day"
            f"?from={start.isoformat()}&to={end.isoformat()}",
            headers, limiter,
        )
        out.extend(d["data"]["candles"])
        start = end + dt.timedelta(days=1)
    return out


# --------------------------------------------------------------- DB targets
@contextmanager
def _conn(target: str, s: Settings) -> Iterator[psycopg.Connection]:
    """'default' = the app's DATABASE_URL (writable borrow); 'cloud' = PUBLISH_DSN."""
    if target == "cloud":
        if not s.publish_dsn:
            raise RuntimeError("PUBLISH_DSN is not set")
        with psycopg.connect(s.publish_dsn, autocommit=False) as c:
            yield c
            c.commit()
    else:
        from app.db import connection

        with connection(s, writable=True) as c:
            yield c


# -------------------------------------------------------------- instruments
def _seed() -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not SEED.exists():
        return out
    with SEED.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out[r["symbol"].upper()] = {
                "isin": r["isin"],
                "name": r["name"] or None,
                "is_equity": r["is_equity"] == "1",
                "symbol_history": r["symbol_history"] or "[]",
            }
    return out


def split_symbol(tradingsymbol: str) -> tuple[str, str]:
    """'DPEL-SM' -> ('DPEL', 'SM'); 'BAJAJ-AUTO' -> ('BAJAJ-AUTO', 'EQ')."""
    if "-" in tradingsymbol:
        base, sfx = tradingsymbol.rsplit("-", 1)
        if sfx in SUFFIXES:
            return base, sfx
    return tradingsymbol, "EQ"


def sync_instruments(targets: list[str], s: Settings) -> dict[str, int]:
    h = _headers(s)
    body = _get(f"{live.API}/instruments/NSE", h, raw=True).decode()
    rows = [r for r in csv.DictReader(io.StringIO(body))
            if r["segment"] == "NSE" and r["instrument_type"] == "EQ"]
    seed = _seed()

    with _conn(targets[0], s) as c, c.cursor(row_factory=tuple_row) as cur:
        cur.execute("SELECT isin, symbol, kite_token, series_flag FROM mkt.instrument")
        existing = {r[1]: {"isin": r[0], "token": r[2], "series": r[3]} for r in cur.fetchall()}

    picked: dict[str, dict] = {}  # isin -> row
    for r in rows:
        ts = r["tradingsymbol"]
        sym, sf = split_symbol(ts)
        if sf == "EQ" and re.search(r"-[A-Z]{1,2}\d*$", ts) and sym not in seed:
            continue  # debt / other series Kite files under EQ (e.g. -N1, -GB)
        known = seed.get(sym)
        prev = existing.get(sym)
        if prev:
            isin, source = prev["isin"], "seed" if not prev["isin"].startswith("KT") else "synthetic"
        elif known:
            isin, source = known["isin"], "seed"
        else:
            isin, source = f"KT{int(r['instrument_token']):010d}", "synthetic"
        name = r["name"] or (known or {}).get("name")
        is_eq = known["is_equity"] if known else not _NOT_EQUITY.search(name or ts)
        row = {
            "isin": isin, "symbol": sym, "tradingsymbol": ts,
            "kite_token": int(r["instrument_token"]), "series_flag": sf, "name": name,
            "isin_source": source, "is_equity": is_eq,
            "symbol_history": (known or {}).get("symbol_history", "[]"),
        }
        # Two live listings for one company (EQ and BE on the same day) -- keep EQ.
        cur_ = picked.get(isin)
        if cur_ is None or (cur_["series_flag"] != "EQ" and sf == "EQ"):
            picked[isin] = row

    stats = {"kite_equity_rows": len(rows), "instruments": len(picked),
             "synthetic": sum(1 for r in picked.values() if r["isin_source"] == "synthetic")}
    for t in targets:
        with _conn(t, s) as c, c.cursor(row_factory=tuple_row) as cur:
            # Free every token first: a token Kite reassigned between two ISINs would
            # otherwise collide on the unique index mid-upsert. The index covers only
            # kite_token > 0, so retired rows may share a negative value (migration 013).
            cur.execute("UPDATE mkt.instrument SET kite_token = -kite_token WHERE kite_token > 0")
            cur.executemany(
                """
                INSERT INTO mkt.instrument (isin, symbol, tradingsymbol, kite_token,
                    series_flag, name, isin_source, is_equity, symbol_history,
                    active, last_seen)
                VALUES (%(isin)s, %(symbol)s, %(tradingsymbol)s, %(kite_token)s,
                    %(series_flag)s, %(name)s, %(isin_source)s, %(is_equity)s,
                    %(symbol_history)s::jsonb, true, current_date)
                ON CONFLICT (isin) DO UPDATE SET
                    symbol = EXCLUDED.symbol, tradingsymbol = EXCLUDED.tradingsymbol,
                    kite_token = EXCLUDED.kite_token, series_flag = EXCLUDED.series_flag,
                    name = COALESCE(EXCLUDED.name, mkt.instrument.name),
                    is_equity = EXCLUDED.is_equity, active = true,
                    last_seen = current_date, updated_at = now()
                """,
                list(picked.values()),
            )
            cur.execute(
                "UPDATE mkt.instrument SET active = false, updated_at = now() "
                "WHERE kite_token < 0"
            )
    log.info("kite_instruments_synced", **stats)
    return stats


# ------------------------------------------------------------------- indices
def last_complete_session(now: dt.datetime | None = None) -> dt.date:
    """Today once the day's candle is final (16:00 IST, after the closing session),
    otherwise yesterday. A candle stored while still forming would later disagree with
    its own final close and be mistaken for a re-adjustment."""
    now = (now or dt.datetime.now(live.IST)).astimezone(live.IST)
    return now.date() if now.time() >= dt.time(16, 0) else now.date() - dt.timedelta(days=1)


def sync_indices(targets: list[str], s: Settings) -> int:
    h = _headers(s)
    lim = _Limiter(s.kite_hist_rps)
    to = last_complete_session()
    rows = []
    for key, tok in INDICES.items():
        for cd in candles(tok, s.kite_index_history_start, to, h, lim):
            rows.append((key, cd[0][:10], cd[1], cd[2], cd[3], cd[4]))
    for t in targets:
        with _conn(t, s) as c, c.cursor(row_factory=tuple_row) as cur:
            cur.executemany(
                """
                INSERT INTO mkt.index_daily (index_key, trade_date, open, high, low, close)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (index_key, trade_date) DO UPDATE SET
                    open = EXCLUDED.open, high = EXCLUDED.high,
                    low = EXCLUDED.low, close = EXCLUDED.close
                """,
                rows,
            )
    log.info("kite_indices_synced", rows=len(rows))
    return len(rows)


# ---------------------------------------------------------------------- bars
def _derive(isin: str, inst: dict, cds: list[list], prior_turnover: list[float],
            s: Settings) -> list[tuple]:
    """Rows for mkt.eod with turnover, adv_20 (20-session mean, as the pipeline had
    it) and in_universe."""
    out = []
    tv = list(prior_turnover)
    uni = inst["is_equity"] and inst["series_flag"] in s.universe_series
    # Kite occasionally returns the same session twice (seen: INE201M01029 on
    # 2023-11-01). Last one wins, and order is by date.
    cds = list({cd[0][:10]: cd for cd in cds}.values())
    cds.sort(key=lambda cd: cd[0][:10])
    for cd in cds:
        d, o, hi, lo, c, v = cd[0][:10], cd[1], cd[2], cd[3], cd[4], cd[5]
        turn = ((hi + lo + c) / 3.0) * v if v is not None else None
        tv.append(turn or 0.0)
        win = tv[-s.adv_window:]
        adv = sum(win) / len(win) if win else None
        out.append((isin, d, inst["symbol"], inst["series_flag"], inst["series_flag"],
                    o, hi, lo, c, v, turn, adv, uni))
    return out


_COLS = ("isin, trade_date, symbol, series, series_flag, o_adj, h_adj, l_adj, c_adj, "
         "v_adj, turnover, adv_20, in_universe")


def _write(targets: list[str], s: Settings, replace: dict[str, list[tuple]],
           upsert: list[tuple]) -> None:
    for t in targets:
        with _conn(t, s) as c, c.cursor(row_factory=tuple_row) as cur:
            if replace:
                cur.execute("DELETE FROM mkt.eod WHERE isin = ANY(%s)", (list(replace),))
                with cur.copy(f"COPY mkt.eod ({_COLS}) FROM STDIN") as cp:
                    for rows in replace.values():
                        for r in rows:
                            cp.write_row(r)
            if upsert:
                cur.executemany(
                    f"""
                    INSERT INTO mkt.eod ({_COLS})
                    VALUES ({", ".join(["%s"] * 13)})
                    -- Series and universe membership are NOT overwritten on an
                    -- existing session: they are facts about that day, and Kite only
                    -- knows today's series. Prices are, because Kite may have fixed them.
                    ON CONFLICT (isin, trade_date) DO UPDATE SET
                        symbol = EXCLUDED.symbol, o_adj = EXCLUDED.o_adj,
                        h_adj = EXCLUDED.h_adj, l_adj = EXCLUDED.l_adj,
                        c_adj = EXCLUDED.c_adj, v_adj = EXCLUDED.v_adj,
                        turnover = EXCLUDED.turnover, adv_20 = EXCLUDED.adv_20,
                        fetched_at = now()
                    """,
                    upsert,
                )
            touched = list(replace) + list({r[0] for r in upsert})
            if touched:
                cur.execute(
                    """
                    UPDATE mkt.instrument i
                       SET bars_from = x.lo, bars_to = x.hi, updated_at = now()
                      FROM (SELECT isin, min(trade_date) lo, max(trade_date) hi
                              FROM mkt.eod WHERE isin = ANY(%s) GROUP BY isin) x
                     WHERE i.isin = x.isin
                    """,
                    (touched,),
                )


def sync_bars(targets: list[str], s: Settings, full: bool = False,
              symbols: list[str] | None = None) -> dict[str, Any]:
    h = _headers(s)
    lim = _Limiter(s.kite_hist_rps)
    today = last_complete_session()

    with _conn(targets[0], s) as c, c.cursor(row_factory=tuple_row) as cur:
        cur.execute(
            "SELECT isin, symbol, kite_token, series_flag, is_equity, bars_to "
            "FROM mkt.instrument WHERE active AND kite_token > 0"
            + (" AND symbol = ANY(%s)" if symbols else ""),
            ((symbols,) if symbols else None),
        )
        insts = [dict(zip(("isin", "symbol", "token", "series_flag", "is_equity",
                           "bars_to"), r)) for r in cur.fetchall()]
        # Stored tail per instrument: closes for the adjustment check, turnover for
        # adv_20's rolling window. One query for all of them.
        cur.execute(
            """
            SELECT isin, trade_date, c_adj, turnover FROM mkt.eod
             WHERE trade_date >= %s ORDER BY isin, trade_date
            """,
            (today - dt.timedelta(days=s.kite_overlap_days * 2 + 60),),
        )
        tail: dict[str, list[tuple]] = {}
        for r in cur.fetchall():
            tail.setdefault(r[0], []).append(r[1:])

    stats = {"instruments": len(insts), "fetched": 0, "refetched": 0, "new": 0,
             "errors": 0, "rows": 0}
    events: list[tuple] = []
    replace: dict[str, list[tuple]] = {}
    upsert: list[tuple] = []
    lock = threading.Lock()

    def one(inst: dict) -> None:
        isin = inst["isin"]
        stored = tail.get(isin, [])
        if full or not inst["bars_to"] or not stored:
            cds = candles(inst["token"], s.kite_history_start, today, h, lim)
            rows = _derive(isin, inst, cds, [], s)
            with lock:
                replace[isin] = rows
                stats["new" if not inst["bars_to"] else "fetched"] += 1
            return
        frm = stored[-min(len(stored), s.kite_overlap_days)][0]
        cds = candles(inst["token"], frm, today, h, lim)
        old = {d.isoformat(): c for d, c, _t in stored}
        diff = None
        for cd in cds:
            oc = old.get(cd[0][:10])
            if oc and abs(cd[4] / oc - 1) > s.kite_adjust_tol:
                diff = (cd[0][:10], cd[4] / oc)
                break
        if diff:
            # Kite re-adjusted this history (split / bonus): replace all of it.
            cds = candles(inst["token"], s.kite_history_start, today, h, lim)
            rows = _derive(isin, inst, cds, [], s)
            with lock:
                replace[isin] = rows
                events.append((isin, today, diff[0], diff[1]))
                stats["refetched"] += 1
            return
        prior = [t or 0.0 for d, _c, t in stored if d.isoformat() < cds[0][0][:10]] if cds else []
        rows = _derive(isin, inst, cds, prior[-(s.adv_window - 1):], s)
        with lock:
            upsert.extend(rows)
            stats["fetched"] += 1

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {ex.submit(one, i): i for i in insts}
        for n, f in enumerate(as_completed(futs), 1):
            try:
                f.result()
            except Exception as exc:  # noqa: BLE001 -- one bad name must not stop the run
                stats["errors"] += 1
                log.warning("kite_bars_failed", symbol=futs[f]["symbol"], error=repr(exc)[:200])
            # Flush in chunks so a 2,800-name backfill never holds 3M rows in memory.
            if len(replace) >= 150 or len(upsert) >= 20000 or n == len(futs):
                with lock:
                    rep, ups = dict(replace), list(upsert)
                    replace.clear()
                    upsert.clear()
                if rep or ups:
                    _write(targets, s, rep, ups)
                    stats["rows"] += sum(len(v) for v in rep.values()) + len(ups)
            if n % 250 == 0:
                log.info("kite_bars_progress", done=n, of=len(futs),
                         secs=round(time.monotonic() - t0))

    if events:
        for t in targets:
            with _conn(t, s) as c, c.cursor(row_factory=tuple_row) as cur:
                cur.executemany(
                    "INSERT INTO mkt.adjustment_event (isin, detected_on, first_diff, ratio) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    events,
                )
    stats["adjustments"] = len(events)
    stats["secs"] = round(time.monotonic() - t0)
    log.info("kite_bars_synced", **stats)
    return stats


def backfill_history(targets: list[str], s: Settings, since: dt.date,
                     symbols: list[str] | None = None) -> dict[str, Any]:
    """Prepend bars from `since` up to each name's first stored session. Insert-only.

    WHY NOT `kite-sync --full`
    --full deletes every name's history and re-COPYs it from Kite, which loses what a
    refetch cannot restore: the circuit flags, and the series / in_universe facts of
    past sessions (Kite only knows today's series). Extending the history needs none
    of that touched, so this only ever INSERTs dates before bars_from.

    SAME ADJUSTMENT BASIS OR NOTHING
    The fetch runs one session past bars_from, and that overlap close must match the
    stored one within kite_adjust_tol. If Kite has re-adjusted since the series was
    stored, prepending today's basis to yesterday's would put a fake split at the seam
    -- so the name is skipped, and the daily sync's re-adjust path (which refetches
    from kite_history_start) rebuilds it whole.
    """
    h = _headers(s)
    lim = _Limiter(s.kite_hist_rps)
    with _conn(targets[0], s) as c, c.cursor(row_factory=tuple_row) as cur:
        cur.execute(
            "SELECT i.isin, i.symbol, i.kite_token, i.series_flag, i.is_equity, i.bars_from, "
            "       e.c_adj "
            "  FROM mkt.instrument i "
            "  JOIN mkt.eod e ON e.isin = i.isin AND e.trade_date = i.bars_from "
            " WHERE i.active AND i.kite_token > 0 AND i.bars_from > %s"
            + (" AND i.symbol = ANY(%s)" if symbols else ""),
            ((since, symbols) if symbols else (since,)),
        )
        insts = [dict(zip(("isin", "symbol", "token", "series_flag", "is_equity",
                           "bars_from", "first_close"), r)) for r in cur.fetchall()]

    stats = {"instruments": len(insts), "extended": 0, "none_earlier": 0,
             "basis_mismatch": 0, "errors": 0, "rows": 0}
    pending: list[tuple] = []
    lock = threading.Lock()

    def one(inst: dict) -> None:
        cds = candles(inst["token"], since, inst["bars_from"], h, lim)
        seam = [cd for cd in cds if cd[0][:10] == inst["bars_from"].isoformat()]
        earlier = [cd for cd in cds if cd[0][:10] < inst["bars_from"].isoformat()]
        if not earlier:
            with lock:
                stats["none_earlier"] += 1      # listed on or after its first stored bar
            return
        if not seam or abs(seam[0][4] / inst["first_close"] - 1) > s.kite_adjust_tol:
            with lock:
                stats["basis_mismatch"] += 1
            log.warning("backfill_basis_mismatch", symbol=inst["symbol"],
                        stored=inst["first_close"], kite=seam[0][4] if seam else None)
            return
        rows = _derive(inst["isin"], inst, earlier, [], s)
        with lock:
            pending.extend(rows)
            stats["extended"] += 1

    def flush() -> None:
        with lock:
            batch = list(pending)
            pending.clear()
        if not batch:
            return
        for t in targets:
            with _conn(t, s) as c, c.cursor(row_factory=tuple_row) as cur:
                cur.executemany(
                    f"INSERT INTO mkt.eod ({_COLS}) VALUES ({', '.join(['%s'] * 13)}) "
                    "ON CONFLICT (isin, trade_date) DO NOTHING",
                    batch,
                )
                cur.execute(
                    """
                    UPDATE mkt.instrument i SET bars_from = x.lo, updated_at = now()
                      FROM (SELECT isin, min(trade_date) lo FROM mkt.eod
                             WHERE isin = ANY(%s) GROUP BY isin) x
                     WHERE i.isin = x.isin
                    """,
                    (list({r[0] for r in batch}),),
                )
        stats["rows"] += len(batch)

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {ex.submit(one, i): i for i in insts}
        for n, f in enumerate(as_completed(futs), 1):
            try:
                f.result()
            except Exception as exc:  # noqa: BLE001 -- one bad name must not stop the run
                stats["errors"] += 1
                log.warning("backfill_failed", symbol=futs[f]["symbol"], error=repr(exc)[:200])
            if len(pending) >= 20000 or n == len(futs):
                flush()
            if n % 250 == 0:
                log.info("backfill_progress", done=n, of=len(futs),
                         rows=stats["rows"], secs=round(time.monotonic() - t0))
    stats["secs"] = round(time.monotonic() - t0)
    log.info("backfill_done", **stats)
    return stats


# -------------------------------------------------------------- review gate
def flag_gaps(targets: list[str], s: Settings) -> int:
    """Hold out any instrument with a close-to-close move beyond kite_gap_limit in the
    last kite_gap_lookback sessions (migration 008 explains why)."""
    n = 0
    for t in targets:
        with _conn(t, s) as c, c.cursor(row_factory=tuple_row) as cur:
            cur.execute(
                """
                WITH cal AS (
                    SELECT min(cal_date) AS since FROM (
                        SELECT cal_date FROM mkt.trading_calendar
                         ORDER BY cal_date DESC LIMIT %(look)s) x),
                r AS (
                    SELECT isin, trade_date,
                           c_adj / NULLIF(lag(c_adj) OVER (PARTITION BY isin ORDER BY trade_date), 0) - 1 AS ret
                      FROM mkt.eod, cal WHERE trade_date >= cal.since),
                bad AS (
                    SELECT DISTINCT ON (isin) isin, trade_date AS gap_date,
                           (CASE WHEN ret > 0 THEN '+' ELSE '' END)
                           || round((ret * 100)::numeric, 1)::text
                           || ' pct close-to-close on ' || trade_date::text
                           || ': unadjusted corporate action?' AS why
                      FROM r WHERE abs(ret) > %(lim)s
                     ORDER BY isin, abs(ret) DESC)
                UPDATE mkt.instrument i
                   SET review_reason = b.why, review_date = b.gap_date
                  FROM (SELECT i2.isin, bad.why, bad.gap_date FROM mkt.instrument i2
                          LEFT JOIN bad ON bad.isin = i2.isin) b
                 WHERE i.isin = b.isin
                   AND (split_part(i.review_reason, ' -- NSE:', 1), i.review_date)
                       IS DISTINCT FROM (b.why, b.gap_date)
                """,
                {"look": s.kite_gap_lookback, "lim": s.kite_gap_limit},
            )
            cur.execute("SELECT count(*) FROM mkt.instrument WHERE review_reason IS NOT NULL")
            n = cur.fetchone()[0]
    log.info("kite_review_gate", held=n)
    return n


# ------------------------------------------------------ pipeline enrichment
def enrich_from_pipeline(targets: list[str], s: Settings, full: bool = False) -> dict:
    """Copy delivery % and NSE traded value onto mkt.eod, and name the corporate action
    behind each review-gate hold, from the pipeline tables where they exist.

    Sessions from the last 40 days are refreshed each run (the pipeline restates late
    files); the whole history on the first run or with --full.
    """
    out: dict[str, int] = {}
    for t in targets:
        with _conn(t, s) as c, c.cursor(row_factory=tuple_row) as cur:
            cur.execute("SELECT to_regclass('gold.eod_adjusted') IS NOT NULL, "
                        "to_regclass('silver.corp_action_event') IS NOT NULL")
            has_gold, has_ca = cur.fetchone()
            n = 0
            if has_gold:
                cur.execute("SELECT count(*) FROM mkt.eod WHERE turnover_nse IS NOT NULL")
                first = cur.fetchone()[0] == 0
                since = s.kite_history_start if (full or first) else dt.date.today() - dt.timedelta(days=40)
                cur.execute("SET LOCAL statement_timeout = 0")
                cur.execute(
                    """
                    UPDATE mkt.eod e
                       SET deliv_pct = g.deliv_pct, turnover_nse = g.turnover
                      FROM (SELECT DISTINCT ON (isin, trade_date)
                                   isin, trade_date, deliv_pct, turnover
                              FROM gold.eod_adjusted
                             WHERE trade_date >= %(since)s
                             ORDER BY isin, trade_date, in_universe DESC, series) g
                     WHERE e.isin = g.isin AND e.trade_date = g.trade_date
                       AND e.trade_date >= %(since)s
                       AND (e.deliv_pct IS DISTINCT FROM g.deliv_pct
                            OR e.turnover_nse IS DISTINCT FROM g.turnover)
                    """,
                    {"since": since},
                )
                n = cur.rowcount
            if has_ca:
                # "-42.2 pct ... unadjusted corporate action?" becomes
                # "... -- NSE: DEMERGER ex 2025-05-14" when the exchange filed one.
                cur.execute(
                    """
                    UPDATE mkt.instrument i
                       SET review_reason = split_part(i.review_reason, ' -- NSE:', 1)
                           || ' -- NSE: ' || ev.type || ' ex ' || ev.ex_date::text
                      FROM (SELECT DISTINCT ON (i2.isin) i2.isin, e.type, e.ex_date
                              FROM mkt.instrument i2
                              JOIN silver.corp_action_event e
                                ON (e.isin = i2.isin OR e.canonical_isin = i2.isin)
                               AND e.superseded_at IS NULL
                               AND e.ex_date BETWEEN i2.review_date - 5 AND i2.review_date + 1
                               AND e.type NOT IN ('AGM', 'EGM', 'NO_ADJUST',
                                                  'INTEREST_PAYMENT', 'REDEMPTION')
                             WHERE i2.review_date IS NOT NULL
                             ORDER BY i2.isin, abs(e.ex_date - i2.review_date)) ev
                     WHERE i.isin = ev.isin
                    """
                )
            out[t] = n
    log.info("pipeline_enriched", rows=out)
    return out


# ---------------------------------------------------------------------- run
def run(targets: list[str] | None = None, full: bool = False,
        symbols: list[str] | None = None, settings: Settings | None = None) -> dict:
    s = settings or get_settings()
    targets = targets or ["default"]
    with _conn(targets[0], s) as c, c.cursor(row_factory=tuple_row) as cur:
        cur.execute("INSERT INTO mkt.sync_run DEFAULT VALUES RETURNING run_id")
        run_id = cur.fetchone()[0]
    out: dict[str, Any] = {"run_id": run_id}
    status = "failed"
    try:
        out["instruments"] = sync_instruments(targets, s)
        out["indices"] = sync_indices(targets, s)
        out["bars"] = sync_bars(targets, s, full=full, symbols=symbols)
        out["review"] = flag_gaps(targets, s)
        try:
            out["enriched"] = enrich_from_pipeline(targets, s, full=full)
        except Exception as exc:  # noqa: BLE001 -- detail only; never fails the sync
            log.warning("pipeline_enrich_failed", error=repr(exc))
            out["enriched"] = None
        status = "ok" if out["bars"]["errors"] == 0 else "partial"
        return out
    finally:
        latest = None
        try:
            with _conn(targets[0], s) as c, c.cursor(row_factory=tuple_row) as cur:
                cur.execute("SELECT max(trade_date) FROM mkt.eod")
                latest = cur.fetchone()[0]
                b = out.get("bars") or {}
                cur.execute(
                    """
                    UPDATE mkt.sync_run SET finished_at = now(), status = %s,
                           instruments = %s, fetched = %s, refetched = %s,
                           new_names = %s, errors = %s, latest_bar = %s, detail = %s
                     WHERE run_id = %s
                    """,
                    (status, b.get("instruments"), b.get("fetched"), b.get("refetched"),
                     b.get("new"), b.get("errors"), latest,
                     json.dumps(out, default=str), run_id),
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("sync_run_log_failed", error=repr(exc))
        out["latest_bar"] = latest

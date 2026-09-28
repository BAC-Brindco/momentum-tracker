"""Bulk and block deals, read from the deals pipeline's Supabase.

WHERE THE DATA COMES FROM
-------------------------
The daily deals report (Z:\\Data Pipelines\\nse-surveillance-pipeline) scrapes NSE's
bulk and block deal files into `bulk_deals` and `block_deals`. This module reads those
two tables over PostgREST with the project's ANON key -- read-only under its RLS -- so
the tracker never writes to, or depends on the schema of, anything but those columns.

    bulk   a single client trading > 0.5% of the company's listed shares in a session
    block  a negotiated trade of >= 5 lakh shares or >= Rs 10 cr in the block window

WHY IT IS ON THE CHART AT ALL
-----------------------------
A volume spike with a named buyer is a different fact from a volume spike. The chart's
volume pane already says "this day was busy"; a deal mark says who made it busy and in
which direction, which is the question a spike immediately raises.

FAILURE MODE
------------
Deals are context, never an input to the scan. If the Supabase is unreachable or the
settings are unset, every function here returns an empty result with a reason, and the
chart and shortlist render without the marks. A network fault must not be a chart fault.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

import structlog

from app.config import Settings, get_settings

log = structlog.get_logger(__name__)

_TABLES = {
    # table -> (kind label, price column)
    "bulk_deals": ("bulk", "avg_price"),
    "block_deals": ("block", "trade_price"),
}

_cache: dict[str, tuple[float, Any]] = {}
_lock = threading.Lock()


def configured(s: Settings | None = None) -> bool:
    """REST credentials present, or the connected database holds the deals tables."""
    s = s or get_settings()
    if s.deals_supabase_url and s.deals_supabase_key:
        return True
    return _probe(s)


def _get(table: str, params: dict[str, str], s: Settings) -> list[dict]:
    url = (
        f"{s.deals_supabase_url.rstrip('/')}/rest/v1/{table}?"
        + urllib.parse.urlencode(params, safe="(),.:*")
    )
    key = s.deals_supabase_key
    req = urllib.request.Request(
        url, headers={"apikey": key, "Authorization": f"Bearer {key}"}
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read())


def _cached(key: str, ttl: int, fn):
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (now, val)
    return val


_db_has_tables: bool | None = None


def _probe(s: Settings) -> bool:
    """Does the connected database carry the deals tables? Checked once per process."""
    global _db_has_tables
    if _db_has_tables is None:
        from app.db import fetch_one

        try:
            r = fetch_one(
                "SELECT to_regclass('public.bulk_deals') IS NOT NULL "
                "AND to_regclass('public.block_deals') IS NOT NULL AS ok",
                settings=s,
            )
            _db_has_tables = bool(r and r["ok"])
        except Exception as exc:  # noqa: BLE001
            log.warning("deals_db_probe_failed", error=repr(exc))
            _db_has_tables = False
        log.info("deals_source", source="db" if _db_has_tables else "rest")
    return _db_has_tables


def _fetch_db(symbols: list[str], since: dt.date, s: Settings) -> list[dict] | None:
    """Direct SQL against public.bulk_deals / block_deals, or None if absent."""
    from app.db import fetch_all

    if not _probe(s):
        return None
    rows = fetch_all(
        """
        SELECT deal_date, symbol, 'bulk' AS kind, buy_sell, client_name, quantity,
               avg_price AS price
          FROM public.bulk_deals
         WHERE symbol = ANY(%(syms)s) AND deal_date >= %(since)s
        UNION ALL
        SELECT deal_date, symbol, 'block', buy_sell, client_name, quantity,
               trade_price
          FROM public.block_deals
         WHERE symbol = ANY(%(syms)s) AND deal_date >= %(since)s
        """,
        {"syms": symbols, "since": since},
        settings=s,
    )
    out = []
    for r in rows:
        qty = int(r["quantity"]) if r["quantity"] is not None else None
        px = float(r["price"]) if r["price"] is not None else None
        out.append(
            {
                "date": r["deal_date"].isoformat(),
                "symbol": r["symbol"],
                "kind": r["kind"],
                "side": "buy" if r["buy_sell"] == "B" else "sell",
                "client": r["client_name"],
                "quantity": qty,
                "price": px,
                "value_cr": round(qty * px / 1e7, 2) if qty and px else None,
            }
        )
    out.sort(key=lambda d: (d["date"], d["kind"], d["side"]), reverse=True)
    return out


def _fetch(symbols: list[str], since: dt.date, s: Settings) -> list[dict]:
    """Every bulk and block deal for `symbols` on or after `since`, newest first.
    Direct database read first; PostgREST only where the tables are not local."""
    if not symbols:
        return []
    try:
        direct = _fetch_db(symbols, since, s)
    except Exception as exc:  # noqa: BLE001 -- e.g. a role without SELECT on public
        log.warning("deals_db_read_failed", error=repr(exc))
        direct = None
    if direct is not None:
        return direct
    if not (s.deals_supabase_url and s.deals_supabase_key):
        return []
    sym_filter = (
        f"eq.{symbols[0]}" if len(symbols) == 1
        # PostgREST in-list; symbols are NSE tickers (A-Z, 0-9, & and -), quoted so
        # an ampersand (M&M) cannot split the list.
        else "in.(" + ",".join(f'"{x}"' for x in symbols) + ")"
    )
    out: list[dict] = []
    for table, (kind, price_col) in _TABLES.items():
        rows = _get(
            table,
            {
                "select": f"deal_date,symbol,client_name,buy_sell,quantity,{price_col}",
                "symbol": sym_filter,
                "deal_date": f"gte.{since.isoformat()}",
                "order": "deal_date.desc",
                "limit": "5000",
            },
            s,
        )
        for r in rows:
            qty = int(r["quantity"]) if r.get("quantity") is not None else None
            px = float(r[price_col]) if r.get(price_col) is not None else None
            out.append(
                {
                    "date": r["deal_date"],
                    "symbol": r["symbol"],
                    "kind": kind,
                    "side": "buy" if r["buy_sell"] == "B" else "sell",
                    "client": r["client_name"],
                    "quantity": qty,
                    "price": px,
                    "value_cr": round(qty * px / 1e7, 2) if qty and px else None,
                }
            )
    out.sort(key=lambda d: (d["date"], d["kind"], d["side"]), reverse=True)
    return out


def for_symbol(
    symbol: str | None, since: dt.date | None = None, settings: Settings | None = None
) -> dict:
    """Deals for one ticker's chart: the rows, and one summary per session."""
    s = settings or get_settings()
    if not symbol:
        return {"available": False, "reason": "no symbol", "deals": [], "days": []}
    if not configured(s):
        return {
            "available": False,
            "reason": "no deals tables in this database and no DEALS_SUPABASE_URL / _KEY",
            "deals": [], "days": [],
        }
    since = since or (dt.date.today() - dt.timedelta(days=s.deals_chart_days))
    try:
        rows = _cached(
            f"sym:{symbol}:{since}", s.deals_cache_seconds,
            lambda: _fetch([symbol], since, s),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("deals_fetch_failed", symbol=symbol, error=repr(exc))
        return {"available": False, "reason": f"deals feed unreachable: {type(exc).__name__}",
                "deals": [], "days": []}
    return {"available": True, "reason": None, "deals": rows, "days": summarise(rows)}


def summarise(rows: list[dict]) -> list[dict]:
    """One entry per (date): what kinds, net quantity, gross value, who.

    The chart marks a SESSION, not a row -- five clients in one block window is one
    event on the chart, with the five names in its tooltip.
    """
    by: dict[str, dict] = {}
    for r in rows:
        d = by.setdefault(
            r["date"],
            {"date": r["date"], "kinds": set(), "buy_qty": 0, "sell_qty": 0,
             "buy_cr": 0.0, "sell_cr": 0.0, "rows": 0},
        )
        d["kinds"].add(r["kind"])
        d["rows"] += 1
        q = r["quantity"] or 0
        v = r["value_cr"] or 0.0
        if r["side"] == "buy":
            d["buy_qty"] += q
            d["buy_cr"] += v
        else:
            d["sell_qty"] += q
            d["sell_cr"] += v
    out = []
    for d in by.values():
        net = d["buy_qty"] - d["sell_qty"]
        out.append(
            {
                **d,
                "kinds": sorted(d["kinds"]),
                "buy_cr": round(d["buy_cr"], 2),
                "sell_cr": round(d["sell_cr"], 2),
                "net_qty": net,
                # Bulk files list both legs when both sides are large clients, so a
                # session can be all buys, all sells, or two-sided.
                "side": "buy" if d["sell_qty"] == 0 else "sell" if d["buy_qty"] == 0
                else "both",
            }
        )
    out.sort(key=lambda d: d["date"])
    return out


def recent_for_symbols(
    symbols: list[str], settings: Settings | None = None
) -> dict[str, list[dict]]:
    """Recent deals for the shortlist, in ONE round-trip per table. symbol -> rows."""
    s = settings or get_settings()
    syms = sorted({x for x in symbols if x})
    if not syms or not configured(s):
        return {}
    since = dt.date.today() - dt.timedelta(days=s.deals_recent_days)
    try:
        rows = _cached(
            f"recent:{since}:{','.join(syms)}", s.deals_cache_seconds,
            lambda: _fetch(syms, since, s),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("deals_recent_failed", error=repr(exc))
        return {}
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["symbol"], []).append(r)
    return out

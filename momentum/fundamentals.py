"""Company fundamentals for the style factors, read from the screener pipeline.

WHERE THE DATA COMES FROM
-------------------------
The screener pipeline (nse-announcements Supabase) refreshes `screener_metrics` from
Screener.in every day: market cap, P/B, P/S, dividend yield, ROE/ROA, D/E, 5-year
sales and profit CAGRs, Piotroski F-score and ~40 more. `v_screener_joined` joins it
to `screener_universe`, which carries the ISIN. This module reads that view over
PostgREST, 1,000 rows a page (the server cap), and keys the result by ISIN.

Measured 2026-10-22 against the tracker's gated universe: 94.7% of the 2,793 ISINs
match, no ISIN appears twice, and all rows share one as_of.

UNITS
-----
Rupee amounts (market_cap, sales, pat, fcf_3y) are Rs crore. Ratios that Screener
shows with a % sign (roe, roa, dividend_yield, CAGRs, earnings_yield) are percent,
not fractions: RELIANCE roe = 8.91 means 8.91%.

A SNAPSHOT, NOT POINT-IN-TIME
-----------------------------
One row per company, as of the latest refresh. Fine for today's exposures; wrong for
a backtest, because it would apply 2026 book values to 2024 prices. factors.py only
ever pairs it with the latest session, and records fundamentals_as_of beside it.

FAILURE MODE
------------
Like deals.py: unreachable or unset returns an empty mapping and a reason. The price
factors do not depend on this, so a network fault costs the fundamental columns only.
"""

from __future__ import annotations

import datetime as dt
import json
import urllib.parse
import urllib.request
from typing import Any

import structlog

from app.config import Settings, get_settings

log = structlog.get_logger(__name__)

VIEW = "v_screener_joined"
COLUMNS = (
    "isin", "screener_ticker", "sector_path", "as_of", "cmp", "market_cap",
    "book_value", "sales", "pat", "fcf_3y", "pb", "dividend_yield", "earnings_yield",
    "roe", "roa", "debt_to_equity", "sales_cagr_5y", "profit_cagr_5y", "eps_growth_5y",
    "f_score",
    # Variability proxy (factors.py): growth over three horizons and the 5y ROE mean.
    "sales_cagr_3y", "sales_cagr_10y", "profit_cagr_3y", "profit_cagr_10y", "roe_5y_avg",
)
PAGE = 1000


def _page(offset: int, s: Settings) -> list[dict[str, Any]]:
    q = urllib.parse.urlencode(
        {"select": ",".join(COLUMNS), "isin": "not.is.null",
         "order": "screener_ticker", "offset": offset, "limit": PAGE}
    )
    key = s.screener_supabase_key or ""
    req = urllib.request.Request(
        f"{s.screener_supabase_url}/rest/v1/{VIEW}?{q}",
        headers={"apikey": key, "Authorization": f"Bearer {key}"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def _num(v: Any) -> float | None:
    # PostgREST serialises numeric as a JSON string; float('NaN') would poison a mean.
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def fetch(settings: Settings | None = None) -> tuple[dict[str, dict], dt.date | None, str | None]:
    """(rows by ISIN, as_of, reason-if-empty). Numbers are floats, never strings."""
    s = settings or get_settings()
    if not (s.screener_supabase_url and s.screener_supabase_key):
        return {}, None, "screener_supabase_url / _key unset"
    rows: list[dict[str, Any]] = []
    try:
        offset = 0
        while True:
            page = _page(offset, s)
            rows.extend(page)
            if len(page) < PAGE:
                break
            offset += PAGE
    except Exception as exc:  # noqa: BLE001 -- any fault here means "no fundamentals"
        log.warning("fundamentals_unreachable", error=f"{type(exc).__name__}: {exc}")
        return {}, None, f"screener database unreachable: {type(exc).__name__}"

    out: dict[str, dict] = {}
    as_of: dt.date | None = None
    for r in rows:
        rec = {k: (r.get(k) if k in ("isin", "screener_ticker", "sector_path", "as_of")
                   else _num(r.get(k))) for k in COLUMNS}
        out[r["isin"]] = rec
        if r.get("as_of"):
            # Dates arrive as strings; compare as dates, not text.
            d = dt.date.fromisoformat(r["as_of"][:10])
            as_of = d if as_of is None or d > as_of else as_of
    log.info("fundamentals_loaded", rows=len(out), as_of=str(as_of))
    return out, as_of, None if out else "screener view returned no rows"

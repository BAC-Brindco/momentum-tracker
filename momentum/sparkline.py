"""Tiny close-price series for the shortlist's inline sparklines.

WHY THIS IS NOT /api/history
----------------------------
/api/history returns ~250 bars plus eight indicator series plus markers and price
lines -- roughly 40KB per security, because it feeds a full candlestick chart. Eleven
rows would be eleven of those requests to draw eleven 80-pixel lines.

This returns closes only, for every candidate in ONE query. Eleven names x 60
sessions is ~660 floats, which is smaller than a single history payload.

WHY THE VALUES ARE SENT RAW AND NORMALISED IN THE BROWSER
---------------------------------------------------------
Candidate prices span two orders of magnitude on any given day (CALSOFT at Rs 39,
WELCORP at Rs 2,554). A sparkline can only show SHAPE, so each one is scaled to its
own min/max at render time. Normalising here would throw away the real closes, which
the tooltip uses to state the actual move -- so the server sends the numbers and the
SVG does the scaling.

The window deliberately spans more than the trigger bar: at 60 sessions a Donchian
breakout shows its base as well as the break, which is the thing worth eyeballing.
A 5-day window would show a line going up and tell you nothing.
"""

from __future__ import annotations

import datetime as dt

from app.config import Settings, get_settings
from app.db import fetch_all


def for_isins(
    isins: list[str],
    trade_date: dt.date,
    sessions: int | None = None,
    settings: Settings | None = None,
) -> dict[str, dict]:
    """{isin: {closes, change_pct, first, last, from, to}} for many ISINs at once.

    Uses ADJUSTED closes (c_adj), like every other price surface in this app: on raw
    prices a split inside the window would draw a cliff that never happened.
    """
    s = settings or get_settings()
    n = sessions or s.sparkline_sessions
    if not isins:
        return {}

    # Bound the window by trading sessions, not calendar days: 60 calendar days is
    # ~41 sessions, so a calendar bound would silently shorten every sparkline.
    days = fetch_all(
        "SELECT cal_date FROM bronze.trading_calendar "
        "WHERE is_trading_day AND cal_date <= %s ORDER BY cal_date DESC LIMIT %s",
        (trade_date, n),
        settings=s,
    )
    if not days:
        return {}
    since = min(r["cal_date"] for r in days)

    rows = fetch_all(
        """
        SELECT DISTINCT ON (g.isin, g.trade_date)
               g.isin, g.trade_date, g.c_adj AS close
          FROM gold.eod_adjusted g
         WHERE g.isin = ANY(%(isins)s)
           AND g.trade_date BETWEEN %(since)s AND %(upto)s
           AND g.c_adj IS NOT NULL
         ORDER BY g.isin, g.trade_date, g.in_universe DESC, g.series
        """,
        {"isins": isins, "since": since, "upto": trade_date},
        settings=s,
    )

    grouped: dict[str, list[tuple[dt.date, float]]] = {}
    for r in rows:
        grouped.setdefault(r["isin"], []).append((r["trade_date"], float(r["close"])))

    out: dict[str, dict] = {}
    for isin, pairs in grouped.items():
        pairs.sort(key=lambda p: p[0])
        closes = [v for _d, v in pairs]
        if len(closes) < 2:
            # One point is not a line. Omit rather than emit a degenerate series the
            # frontend would have to special-case.
            continue
        first, last = closes[0], closes[-1]
        out[isin] = {
            "closes": [round(v, 2) for v in closes],
            "change_pct": round((last / first - 1.0) * 100.0, 2) if first else None,
            "first": round(first, 2),
            "last": round(last, 2),
            "from": pairs[0][0].isoformat(),
            "to": pairs[-1][0].isoformat(),
            "sessions": len(closes),
        }
    return out

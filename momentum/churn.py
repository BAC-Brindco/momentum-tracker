"""What changed since the last scan: new entries, drops, and time on the list.

WHY THIS EXISTS
---------------
The shortlist answers "what qualifies today". It does not answer "what is NEW
today", and those are different questions with different actions behind them. A
name that fired a breakout this morning is a decision to make; a name in its
eleventh session on the list is either already held or already passed over.

Without this, every morning looks like eleven fresh ideas, and re-reading the same
eight names as if they were new is how a scanner turns into noise.

THE COMPARISON IS AGAINST THE PREVIOUS SCAN, NOT A FIXED WINDOW
---------------------------------------------------------------
"Yesterday" is whatever scan date precedes this one in momentum.scan_run, not
today-minus-one. Over a weekend or a holiday cluster that is three or four
calendar days back, and comparing against a calendar date would report every name
as new every Monday.

DAYS ON LIST COUNTS CONSECUTIVE APPEARANCES
-------------------------------------------
A name that qualified, dropped off for a week, then qualified again is NEW again --
it is a fresh setup, not a continuation. So the streak breaks on any gap rather
than counting total appearances ever.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from app.config import Settings, get_settings
from app.db import fetch_all, fetch_one


def scan_dates(limit: int = 40, settings: Settings | None = None) -> list[dt.date]:
    """Successful scan dates, newest first."""
    rows = fetch_all(
        "SELECT trade_date FROM momentum.scan_run WHERE status = 'success' "
        "ORDER BY trade_date DESC LIMIT %s",
        (limit,),
        settings=settings,
    )
    return [r["trade_date"] for r in rows]


def whats_new(
    trade_date: dt.date | None = None, settings: Settings | None = None
) -> dict[str, Any]:
    """New entries, drops, and per-name streaks for a scan date.

    Returns available=False with a reason when there is nothing to compare
    against -- a first-ever scan has no "new", and reporting all eleven names as
    new would be technically true and practically useless.
    """
    s = settings or get_settings()
    dates = scan_dates(60, s)
    if not dates:
        return {"available": False, "reason": "no scans on record"}

    today = trade_date or dates[0]
    if today not in dates:
        return {"available": False, "reason": f"no successful scan for {today}"}

    idx = dates.index(today)
    prior = dates[idx + 1] if idx + 1 < len(dates) else None

    cur = fetch_all(
        """
        SELECT isin, symbol, sector, rank, conviction, rs_pctile, signals,
               entry_ref, stop, one_r, shares, pct_book, trader_sheet
          FROM momentum.candidate WHERE trade_date = %s ORDER BY rank
        """,
        (today,),
        settings=s,
    )
    if prior is None:
        return {
            "available": False,
            "reason": "only one scan on record; nothing to compare against",
            "as_of": today.isoformat(),
            "candidates": len(cur),
        }

    prev = fetch_all(
        "SELECT isin, symbol, sector, rank, conviction FROM momentum.candidate "
        "WHERE trade_date = %s",
        (prior,),
        settings=s,
    )
    prev_by_isin = {r["isin"]: r for r in prev}
    cur_by_isin = {r["isin"]: r for r in cur}

    # ------------------------------------------------------------ streaks
    # One query for every candidate's recent appearances, then the streak is
    # counted in Python -- a SQL window function would need the trading calendar
    # to know what "consecutive" means across weekends.
    streak: dict[str, int] = {}
    first_seen: dict[str, dt.date] = {}
    if cur_by_isin:
        hist = fetch_all(
            """
            SELECT isin, trade_date FROM momentum.candidate
             WHERE isin = ANY(%s) AND trade_date <= %s
             ORDER BY isin, trade_date DESC
            """,
            (list(cur_by_isin), today),
            settings=s,
        )
        seen: dict[str, list[dt.date]] = {}
        for r in hist:
            seen.setdefault(r["isin"], []).append(r["trade_date"])

        # dates[] is the ordered list of scan dates, newest first, so walking it
        # in step with a name's appearances is what makes "consecutive" mean
        # consecutive SESSIONS rather than consecutive calendar days.
        for isin, appear in seen.items():
            aset = set(appear)
            n = 0
            for d in dates[idx:]:
                if d in aset:
                    n += 1
                else:
                    break
            streak[isin] = n
            first_seen[isin] = min(appear)

    new_entries = []
    for r in cur:
        if r["isin"] in prev_by_isin:
            continue
        new_entries.append(
            {
                **{k: r[k] for k in (
                    "isin", "symbol", "sector", "rank", "conviction", "rs_pctile",
                    "entry_ref", "stop", "one_r", "shares", "pct_book", "trader_sheet",
                )},
                "signals": list(r["signals"] or []),
                "days_on_list": streak.get(r["isin"], 1),
            }
        )

    dropped = [
        {
            "isin": r["isin"], "symbol": r["symbol"], "sector": r["sector"],
            "prior_rank": r["rank"], "prior_conviction": r["conviction"],
        }
        for r in prev
        if r["isin"] not in cur_by_isin
    ]

    carried = []
    for r in cur:
        p = prev_by_isin.get(r["isin"])
        if p is None:
            continue
        carried.append(
            {
                "isin": r["isin"], "symbol": r["symbol"], "rank": r["rank"],
                "prior_rank": p["rank"],
                # Positive = moved UP the list.
                "rank_change": (p["rank"] - r["rank"]) if p["rank"] else None,
                "conviction": r["conviction"],
                "conviction_change": (
                    round(r["conviction"] - p["conviction"], 2)
                    if (r["conviction"] is not None and p["conviction"] is not None)
                    else None
                ),
                "days_on_list": streak.get(r["isin"], 1),
                "first_seen": first_seen[r["isin"]].isoformat()
                if r["isin"] in first_seen else None,
            }
        )

    return {
        "available": True,
        "as_of": today.isoformat(),
        "compared_to": prior.isoformat(),
        "sessions_between": idx_gap(dates, today, prior),
        "counts": {
            "candidates": len(cur),
            "new": len(new_entries),
            "carried": len(carried),
            "dropped": len(dropped),
        },
        "new_entries": new_entries,
        "carried": carried,
        "dropped": dropped,
    }


def idx_gap(dates: list[dt.date], a: dt.date, b: dt.date) -> int:
    """Scan sessions between two dates -- 1 when they are adjacent scans."""
    try:
        return abs(dates.index(a) - dates.index(b))
    except ValueError:
        return 0


def annotate(trade_date: dt.date, settings: Settings | None = None) -> dict[str, dict]:
    """Per-ISIN {is_new, days_on_list, first_seen, rank_change} for a scan date.

    Used to decorate /api/scan so the table can mark new rows without the
    frontend making a second request and joining two payloads itself.
    """
    w = whats_new(trade_date, settings)
    if not w.get("available"):
        # A first scan has no comparison, so nothing is marked new. Reporting
        # every name as new on day one would be true and useless.
        return {}

    out: dict[str, dict] = {}
    for r in w["new_entries"]:
        out[r["isin"]] = {
            "is_new": True,
            "days_on_list": r["days_on_list"],
            "first_seen": w["as_of"],
            "rank_change": None,
        }
    for r in w["carried"]:
        out[r["isin"]] = {
            "is_new": False,
            "days_on_list": r["days_on_list"],
            "first_seen": r["first_seen"],
            "rank_change": r["rank_change"],
        }
    return out

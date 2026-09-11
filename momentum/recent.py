"""The trailing two weeks of shortlists, and which names kept coming back.

WHY THIS EXISTS
---------------
The dashboard shows today. churn.whats_new shows today versus the one scan before
it. Neither answers the question an operator actually asks after a fortnight of
using the thing: *what has this scanner been telling me lately, and what does it
keep telling me?*

Those are two different uses and this module serves both:

  * the GRID -- every session's shortlist side by side, so a name's history is read
    across a row instead of reconstructed from memory or from ten screenshots.
  * the REPEATS -- how many of those sessions each name appeared on. A name on nine
    of ten sessions is a persistent setup; the same name seen once and forgotten is
    noise. Without the count they look identical on any single morning.

THE WINDOW IS TRADING SESSIONS, AND GAPS ARE SHOWN, NOT CLOSED
--------------------------------------------------------------
The window is the last N sessions from bronze.trading_calendar -- not the last N
calendar days, and not the last N scans. Each of the three gives a different answer
and only the first matches "the last two weeks of trading".

Sessions with no successful scan are RETURNED with `scanned: false` rather than
skipped. This matters for reading the counts: at the time of writing, eight of the
last ten sessions carry a scan, so "appeared 4 times" means four of EIGHT
opportunities, not four of ten. Silently compressing the window to the scans that
exist would turn a missed run into an apparent absence of signal -- the scanner
would look like it went quiet when in fact it never ran. `sessions_scanned` and
`coverage_note` carry that distinction into the payload so the UI cannot lose it.

APPEARANCES ARE TOTAL; STREAK IS CONSECUTIVE. BOTH ARE REPORTED
---------------------------------------------------------------
`appearances` counts every scanned session the name qualified on, including after a
gap. `streak` counts only the consecutive run ending at the most recent session it
appeared on -- which is what churn.py already means by days_on_list, and it breaks
on any gap because a name that dropped off for a week and came back is a fresh setup
rather than a continuation.

They answer different questions and the difference is informative: appearances 6 /
streak 1 is a name that keeps re-qualifying and keeps failing to hold, which is not
the same animal as appearances 6 / streak 6.

A PRUNED SESSION IS NOT AN EMPTY ONE
------------------------------------
scan_run records how many candidates a session produced; the candidate table holds
the rows themselves. Those can disagree -- the cloud database retains scan_run for
every session but only a trailing window of candidate rows, so an older session can
say "18 candidates" while holding none of them.

Rendering that as "scanned, 0 names" would be a lie of exactly the kind this module
exists to avoid: it reads as "nothing qualified that day" when the truth is "eighteen
names qualified and we no longer keep them". So each session carries BOTH counts plus
`rows_retained`, and the grid marks the column rather than showing a zero.

This also protects the appearance counts. A name cannot be credited for a session
whose rows are gone, so `sessions_counted` -- the real denominator -- is the sessions
that both ran AND still have rows, which is what appearance_pct divides by.

RANK IS KEPT PER SESSION
------------------------
Each appearance carries its rank, so the row shows whether a name is climbing the
list or decaying down it while technically still on it. `best_rank` is the high
water mark and is what the repeats table sorts on after the count, because a name
that reached rank 2 twice is more interesting than one that sat at rank 30 twice.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import structlog

from app.config import Settings, get_settings
from app.db import fetch_all

from . import loader
from .signals import registry

log = structlog.get_logger(__name__)

# Ten sessions ~= two trading weeks, which is the window the shortlist is actually
# reviewed over. Capped in the route rather than here.
DEFAULT_SESSIONS = 10


def _sessions(
    days: int, upto: dt.date | None = None, settings: Settings | None = None
) -> list[dt.date]:
    s = settings or get_settings()
    end = upto or loader.latest_trade_date(s)
    if end is None:
        return []
    return loader.trading_days(end, days, s)


def recent(
    days: int = DEFAULT_SESSIONS,
    upto: dt.date | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """The last `days` trading sessions of shortlists, plus per-name repeat counts."""
    s = settings or get_settings()

    sessions = _sessions(days, upto, s)
    if not sessions:
        return {
            "available": False,
            "reason": "no trading sessions on record",
            "sessions": [],
            "names": [],
            "repeats": [],
        }

    lo, hi = sessions[0], sessions[-1]

    runs = {
        r["trade_date"]: r
        for r in fetch_all(
            """
            SELECT trade_date, status, candidate_rows, regime_state, risk_multiplier
              FROM momentum.scan_run
             WHERE trade_date BETWEEN %s AND %s
            """,
            (lo, hi),
            settings=s,
        )
    }
    scanned = [d for d in sessions if (runs.get(d) or {}).get("status") == "success"]

    rows = fetch_all(
        """
        SELECT trade_date, isin, symbol, sector, rank, conviction, rs_pctile,
               close, entry_ref, stop, one_r, pct_book, signals, trader_sheet
          FROM momentum.candidate
         WHERE trade_date = ANY(%s)
         ORDER BY trade_date DESC, rank
        """,
        (scanned,),
        settings=s,
    ) if scanned else []

    # ------------------------------------------------------------- per session
    by_date: dict[dt.date, list[dict[str, Any]]] = {d: [] for d in scanned}
    for r in rows:
        by_date[r["trade_date"]].append(r)

    # Sessions that ran AND whose candidate rows are still held. This, not `scanned`,
    # is the denominator for appearance counts: a name cannot be credited for a
    # session whose rows have been pruned.
    counted = [d for d in scanned if by_date.get(d)]

    session_rows = []
    for d in reversed(sessions):  # newest first, the order the UI reads in
        run = runs.get(d)
        status = (run or {}).get("status")
        present = len(by_date.get(d, []))
        recorded = (run or {}).get("candidate_rows")
        session_rows.append(
            {
                "trade_date": d.isoformat(),
                "scanned": status == "success",
                # 'failed' and 'never ran' are different operational facts and the
                # grid header says which.
                "status": status or "not_run",
                "candidates": present,
                # What the scan RECORDED producing, from scan_run. When this exceeds
                # the rows actually present, the rows were pruned -- the session is
                # not empty, it is unretained.
                "recorded_candidates": recorded,
                "rows_retained": bool(
                    status != "success" or present or not recorded
                ),
                "regime_state": (run or {}).get("regime_state"),
                "risk_multiplier": (run or {}).get("risk_multiplier"),
                "names": [
                    {
                        "isin": r["isin"],
                        "symbol": r["symbol"],
                        "rank": r["rank"],
                        "conviction": r["conviction"],
                        "sector": r["sector"],
                    }
                    for r in by_date.get(d, [])
                ],
            }
        )

    # ---------------------------------------------------------------- per name
    agg: dict[str, dict[str, Any]] = {}
    for r in rows:
        e = agg.setdefault(
            r["isin"],
            {
                "isin": r["isin"],
                "symbol": r["symbol"],
                "sector": r["sector"],
                "appearances": 0,
                "dates": [],
                "ranks": {},
                "best_rank": None,
                "worst_rank": None,
            },
        )
        e["appearances"] += 1
        e["dates"].append(r["trade_date"])
        e["ranks"][r["trade_date"].isoformat()] = r["rank"]
        if r["rank"] is not None:
            e["best_rank"] = (
                r["rank"] if e["best_rank"] is None else min(e["best_rank"], r["rank"])
            )
            e["worst_rank"] = (
                r["rank"] if e["worst_rank"] is None else max(e["worst_rank"], r["rank"])
            )
        # rows arrive newest-first, so the first row seen for an ISIN is its latest.
        if "latest" not in e:
            e["latest"] = {
                "trade_date": r["trade_date"].isoformat(),
                "rank": r["rank"],
                "conviction": r["conviction"],
                "rs_pctile": r["rs_pctile"],
                "close": r["close"],
                "entry_ref": r["entry_ref"],
                "stop": r["stop"],
                "one_r": r["one_r"],
                "pct_book": r["pct_book"],
                "trader_sheet": r["trader_sheet"],
                "signals": [registry.canonical_name(x) for x in (r["signals"] or [])],
                "signal_labels": [
                    registry.label_for(x) for x in (r["signals"] or [])
                ],
            }

    # Streak, counted against the SCANNED sessions in order. Walking the session list
    # rather than the name's own dates is what makes a gap break the streak even when
    # the gap is a weekend-shaped hole in the scan record.
    newest_first = list(reversed(scanned))
    for e in agg.values():
        seen = set(e["dates"])
        start = next((i for i, d in enumerate(newest_first) if d in seen), None)
        n = 0
        if start is not None:
            for d in newest_first[start:]:
                if d in seen:
                    n += 1
                else:
                    break
        e["streak"] = n
        e["current"] = bool(newest_first and newest_first[0] in seen)
        e["first_seen"] = min(e["dates"]).isoformat()
        e["last_seen"] = max(e["dates"]).isoformat()
        e["appearance_pct"] = (
            round(100.0 * e["appearances"] / len(counted), 1) if counted else None
        )
        e["dates"] = [d.isoformat() for d in sorted(e["dates"], reverse=True)]

    names = sorted(
        agg.values(),
        key=lambda e: (
            -e["appearances"],
            e["best_rank"] if e["best_rank"] is not None else 10**6,
            e["symbol"] or "",
        ),
    )
    # Item 5: the ones that came back. A single appearance is the base case, not a
    # finding, so the repeats view starts at two.
    repeats = [e for e in names if e["appearances"] >= 2]

    log.info(
        "recent_built",
        sessions=len(sessions),
        scanned=len(scanned),
        distinct_names=len(names),
        repeats=len(repeats),
    )

    return {
        "available": bool(scanned),
        "reason": None if scanned else "no successful scan in the window",
        "from": lo.isoformat(),
        "to": hi.isoformat(),
        "sessions_requested": days,
        "sessions_in_window": len(sessions),
        "sessions_scanned": len(scanned),
        # The denominator appearance counts actually use. Equal to sessions_scanned
        # unless an older session's rows have been pruned.
        "sessions_counted": len(counted),
        "scanned_dates": [d.isoformat() for d in reversed(scanned)],
        "missing_dates": [
            d.isoformat() for d in reversed(sessions) if d not in set(scanned)
        ],
        "pruned_dates": [
            d.isoformat() for d in reversed(scanned) if d not in set(counted)
        ],
        "coverage_note": (
            f"{len(scanned)} of the last {len(sessions)} trading sessions carry a "
            f"successful scan. Appearance counts are out of {len(counted)}, not "
            f"{len(sessions)} -- a session with no scan is a run that did not happen, "
            "not a day the name failed to qualify."
            + (
                f" {len(scanned) - len(counted)} scanned session(s) no longer retain "
                "their candidate rows and are excluded from the counts: the scan ran "
                "and produced names, they are simply not kept this far back."
                if len(counted) < len(scanned)
                else ""
            )
        ),
        "sessions": session_rows,
        "names": names,
        "repeats": repeats,
        "counts": {
            "distinct_names": len(names),
            "repeat_names": len(repeats),
            "one_off_names": len(names) - len(repeats),
            "max_appearances": max((e["appearances"] for e in names), default=0),
        },
        "notes": {
            "appearances_vs_streak": (
                "appearances counts every scanned session the name qualified on. "
                "streak counts only the consecutive run ending at its most recent "
                "appearance, and breaks on any gap -- a name that dropped off and "
                "came back is a fresh setup, not a continuation."
            ),
            "entries": (
                "Entry, stop and 1R are the values recorded on that session's scan. "
                "They are next-open references from a bar that has already closed, "
                "not fills, and they are not restated to today's price."
            ),
        },
    }

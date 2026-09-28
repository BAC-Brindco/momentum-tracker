"""Optional detail from the NSE EOD pipeline's tables, when they are present.

Kite is the tracker's source of record (see migration 006). The pipeline still runs,
in the same Supabase project, and carries what Kite does not: the exchange's
corporate-action feed, delivery % and NSE's traded value. This module is the ONE
place the tracker reads pipeline tables, and every reader checks the table exists
first -- a missing or broken pipeline means a less detailed chart, never a failed
scan or a 500.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import structlog

from app.config import Settings, get_settings
from app.db import fetch_all, fetch_one

log = structlog.get_logger(__name__)

_present: dict[str, bool] = {}

# Event types worth showing a trader. AGM/EGM are meeting dates, NO_ADJUST is the
# pipeline's own bookkeeping, and interest/redemption belong to debt instruments.
SHOWN_TYPES = (
    "DIVIDEND", "INTERIM_DIVIDEND", "SPECIAL_DIVIDEND", "BONUS", "BONUS_PREFERENCE",
    "SPLIT", "RIGHTS", "BUYBACK", "DEMERGER", "RETURN_OF_CAPITAL", "CAPITAL_REDUCTION",
)
# Events that change the price series (so the chart says why a line moved).
PRICE_EVENTS = {"BONUS", "BONUS_PREFERENCE", "SPLIT", "RIGHTS", "DEMERGER",
                "RETURN_OF_CAPITAL", "CAPITAL_REDUCTION", "SPECIAL_DIVIDEND"}


def has(table: str, s: Settings | None = None) -> bool:
    """Does the connected database carry `table`? Probed once per process."""
    if table not in _present:
        try:
            r = fetch_one("SELECT to_regclass(%s) IS NOT NULL AS ok", (table,), settings=s)
            _present[table] = bool(r and r["ok"])
        except Exception as exc:  # noqa: BLE001
            log.warning("pipeline_probe_failed", table=table, error=repr(exc))
            _present[table] = False
    return _present[table]


def label(ev: dict[str, Any]) -> str:
    t = (ev.get("type") or "").upper()
    num, den = ev.get("ratio_num"), ev.get("ratio_den")
    ratio = f" {int(num)}:{int(den)}" if num and den else ""
    amt = ev.get("div_amount")
    if "DIVIDEND" in t:
        base = {"INTERIM_DIVIDEND": "Interim div", "SPECIAL_DIVIDEND": "Special div"}.get(t, "Dividend")
        return f"{base} ₹{float(amt):g}" if amt else base
    if t == "BONUS" or t == "BONUS_PREFERENCE":
        return f"Bonus{ratio}"
    if t == "SPLIT":
        return f"Split{ratio}" if ratio else "Split"
    if t == "RIGHTS":
        px = ev.get("sub_price")
        return f"Rights{ratio}" + (f" @₹{float(px):g}" if px else "")
    return t.replace("_", " ").title()


def corporate_actions(
    isin: str, since: dt.date, until: dt.date | None = None, s: Settings | None = None
) -> list[dict[str, Any]]:
    """Exchange corporate actions for one security, including announced future ones.

    Resolved through silver.isin_link when present: a face-value split reissues the
    ISIN, and an event filed under the old identity belongs on the same chart.
    """
    s = s or get_settings()
    if not has("silver.corp_action_event", s):
        return []
    until = until or (dt.date.today() + dt.timedelta(days=120))
    chain = (
        """
        WITH chain AS (
            SELECT l2.isin FROM silver.isin_link l1
              JOIN silver.isin_link l2 ON l2.canonical_isin = l1.canonical_isin
             WHERE l1.isin = %(isin)s
            UNION SELECT %(isin)s)
        """
        if has("silver.isin_link", s) else "WITH chain AS (SELECT %(isin)s AS isin)"
    )
    try:
        rows = fetch_all(
            chain + """
            SELECT DISTINCT ON (e.ex_date, e.type, e.div_amount, e.ratio_num)
                   e.ex_date, e.record_date, e.type, e.ratio_num, e.ratio_den,
                   e.div_amount, e.sub_price, e.is_special, e.raw_purpose
              FROM silver.corp_action_event e
             WHERE (e.isin IN (SELECT isin FROM chain)
                    OR e.canonical_isin IN (SELECT isin FROM chain))
               AND e.superseded_at IS NULL
               AND e.ex_date BETWEEN %(since)s AND %(until)s
               AND e.type = ANY(%(types)s)
             ORDER BY e.ex_date, e.type, e.div_amount, e.ratio_num
            """,
            {"isin": isin, "since": since, "until": until, "types": list(SHOWN_TYPES)},
            settings=s,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("pipeline_ca_failed", isin=isin, error=repr(exc))
        return []
    today = dt.date.today()
    out = []
    for r in rows:
        ev = dict(r)
        out.append({
            "ex_date": ev["ex_date"].isoformat(),
            "record_date": ev["record_date"].isoformat() if ev.get("record_date") else None,
            "type": ev["type"],
            "label": label(ev),
            "purpose": ev.get("raw_purpose"),
            "div_amount": float(ev["div_amount"]) if ev.get("div_amount") is not None else None,
            "ratio": (f"{int(ev['ratio_num'])}:{int(ev['ratio_den'])}"
                      if ev.get("ratio_num") and ev.get("ratio_den") else None),
            "price_event": ev["type"] in PRICE_EVENTS,
            "upcoming": ev["ex_date"] > today,
        })
    return out


def upcoming_for(isins: list[str], days: int = 21, s: Settings | None = None) -> dict[str, list[dict]]:
    """Announced corporate actions going ex in the next `days`, per ISIN, one query."""
    s = s or get_settings()
    if not isins or not has("silver.corp_action_event", s):
        return {}
    try:
        rows = fetch_all(
            """
            SELECT DISTINCT ON (e.isin, e.ex_date, e.type)
                   e.isin, e.ex_date, e.type, e.ratio_num, e.ratio_den, e.div_amount,
                   e.sub_price, e.raw_purpose
              FROM silver.corp_action_event e
             WHERE e.isin = ANY(%(isins)s) AND e.superseded_at IS NULL
               AND e.ex_date BETWEEN current_date AND current_date + %(days)s
               AND e.type = ANY(%(types)s)
             ORDER BY e.isin, e.ex_date, e.type
            """,
            {"isins": isins, "days": days, "types": list(SHOWN_TYPES)},
            settings=s,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("pipeline_upcoming_failed", error=repr(exc))
        return {}
    out: dict[str, list[dict]] = {}
    for r in rows:
        ev = dict(r)
        out.setdefault(ev["isin"], []).append(
            {"ex_date": ev["ex_date"].isoformat(), "type": ev["type"], "label": label(ev)}
        )
    return out


def delivery_avg(isin: str, upto: dt.date, n: int = 20, s: Settings | None = None) -> float | None:
    """Mean delivery % over the last n sessions with a reading (from mkt.eod, which
    kite-sync enriches from the pipeline)."""
    try:
        r = fetch_one(
            """
            SELECT avg(deliv_pct) AS a FROM (
                SELECT deliv_pct FROM mkt.eod
                 WHERE isin = %s AND trade_date <= %s AND deliv_pct IS NOT NULL
                 ORDER BY trade_date DESC LIMIT %s) x
            """,
            (isin, upto, n),
            settings=s,
        )
        return round(float(r["a"]), 1) if r and r["a"] is not None else None
    except Exception:  # noqa: BLE001
        return None

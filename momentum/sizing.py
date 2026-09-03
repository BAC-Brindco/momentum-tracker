"""Position sizing and cap flags. Risk-first: 1R decides size, price does not.

    risk_budget = BOOK_VALUE * RISK_PCT * regime_multiplier
    shares      = floor(risk_budget / one_r)
    position    = shares * entry_ref

The point of sizing off 1R rather than a fixed rupee amount is that every position
risks the same money regardless of the stock's volatility: a wide-ATR name gets fewer
shares, a tight one more. A fixed position size would make the volatile name the
dominant driver of P&L without anyone deciding that.

RISK_OFF MEANS ZERO, AND ZERO IS HONEST
---------------------------------------
regime_multiplier is 0.0 in risk_off, so risk_budget is 0 and shares is 0. The
candidates are still computed, ranked and displayed -- you want to see what is
setting up even when you are not buying -- but the size says zero rather than a
number you should not act on. The UI shows the regime strip in red above the table
so the zero has an explanation.

CAPS ARE FLAGS, NOT ENFORCEMENT
-------------------------------
max_position_pct and sector_cap can be checked from the candidate alone.
portfolio_heat_cap cannot: real heat is open risk across positions we hold, and this
app has no position book (out of scope). What IS computed is the heat the shortlist
WOULD add if every candidate were taken at full size -- labelled prospective_heat so
it is never mistaken for live exposure.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from app.config import Settings, get_settings


@dataclass
class Sizing:
    shares: int
    one_r: float | None
    entry_ref: float | None
    stop: float | None
    position_value: float
    pct_book: float
    risk_amount: float
    breach_flags: list[str] = field(default_factory=list)

    def to_api(self) -> dict:
        return {
            "shares": self.shares,
            "one_r": self.one_r,
            "entry_ref": self.entry_ref,
            "stop": self.stop,
            "position_value": self.position_value,
            "pct_book": self.pct_book,
            "risk_amount": self.risk_amount,
            "breach_flags": self.breach_flags,
        }


def size_position(
    entry_ref: float | None,
    stop: float | None,
    one_r: float | None,
    risk_multiplier: float,
    settings: Settings | None = None,
) -> Sizing:
    s = settings or get_settings()
    zero = Sizing(
        shares=0, one_r=one_r, entry_ref=entry_ref, stop=stop,
        position_value=0.0, pct_book=0.0, risk_amount=0.0,
    )

    if entry_ref is None or one_r is None or entry_ref <= 0:
        zero.breach_flags.append("no_entry_reference")
        return zero
    if one_r <= 0:
        # A stop at or above entry. Dividing by it would give infinite or negative
        # shares, so this is refused rather than clamped -- a signal that produced it
        # has a bug, and a silently-clamped size would hide that.
        zero.breach_flags.append("invalid_one_r")
        return zero

    budget = s.risk_budget_full * risk_multiplier
    if budget <= 0:
        zero.breach_flags.append("regime_risk_off")
        return zero

    shares = int(math.floor(budget / one_r))
    if shares <= 0:
        # 1R is larger than the whole risk budget: a single share risks more than
        # allowed. Correct answer is zero, not one.
        zero.breach_flags.append("one_r_exceeds_risk_budget")
        return zero

    position_value = shares * entry_ref
    pct_book = position_value / s.book_value if s.book_value > 0 else 0.0

    flags: list[str] = []
    if pct_book > s.max_position_pct:
        flags.append("max_position_pct")

    return Sizing(
        shares=shares,
        one_r=one_r,
        entry_ref=entry_ref,
        stop=stop,
        position_value=position_value,
        pct_book=pct_book,
        risk_amount=shares * one_r,
        breach_flags=flags,
    )


def apply_sector_cap(
    candidates: list[dict], settings: Settings | None = None
) -> list[dict]:
    """Flag candidates whose sector's combined weight would breach sector_cap.

    Walks the ranked list top-down accumulating sector weight, and flags from the
    point the cap is crossed -- so the highest-ranked names in a hot sector stay
    clean and the marginal ones carry the flag. That matches how the cap would
    actually bind if you filled the list in rank order.

    Unmapped sector (None) is skipped: we cannot attribute the weight, and inventing
    an "Unknown" bucket would create a fake concentration.
    """
    s = settings or get_settings()
    running: dict[str, float] = {}
    for c in candidates:
        sec = c.get("sector")
        if sec is None:
            continue
        running[sec] = running.get(sec, 0.0) + (c.get("pct_book") or 0.0)
        if running[sec] > s.sector_cap:
            flags = list(c.get("breach_flags") or [])
            if "sector_cap" not in flags:
                flags.append("sector_cap")
            c["breach_flags"] = flags
    return candidates


def prospective_heat(
    candidates: list[dict], settings: Settings | None = None
) -> dict:
    """Risk the shortlist would add if every candidate were taken at full size.

    NOT live portfolio heat -- this app holds no positions (out of scope). Named
    prospective so the dashboard footer cannot imply otherwise.
    """
    s = settings or get_settings()
    total_risk = sum((c.get("risk_amount") or 0.0) for c in candidates)
    heat = total_risk / s.book_value if s.book_value > 0 else 0.0

    by_sector: dict[str, float] = {}
    for c in candidates:
        sec = c.get("sector")
        if sec is None:
            continue
        by_sector[sec] = by_sector.get(sec, 0.0) + (c.get("pct_book") or 0.0)
    max_sector = max(by_sector.items(), key=lambda kv: kv[1]) if by_sector else (None, 0.0)

    return {
        "prospective_heat_pct": 100.0 * heat,
        "heat_cap_pct": 100.0 * s.portfolio_heat_cap,
        "heat_breaches_cap": heat > s.portfolio_heat_cap,
        "candidate_count": len(candidates),
        "max_sector": max_sector[0],
        "max_sector_pct_book": 100.0 * max_sector[1],
        "sector_cap_pct": 100.0 * s.sector_cap,
        "note": "prospective: risk the shortlist would ADD; no open positions are tracked",
    }

"""Sizing arithmetic, and the refusals that matter more than the arithmetic.

Every expected number here is computed by hand from
    shares = floor(BOOK * RISK_PCT * regime_mult / one_r)
so a change in the formula fails loudly rather than shifting position sizes quietly.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from momentum import sizing


def S(**over) -> Settings:
    base = dict(
        book_value=10_000_000.0,
        risk_pct=0.005,
        max_position_pct=0.12,
        sector_cap=0.25,
        portfolio_heat_cap=0.06,
    )
    base.update(over)
    return Settings(**base)


# ------------------------------------------------------------------ the formula
def test_shares_is_floor_of_budget_over_one_r():
    s = S()
    # budget = 10,000,000 * 0.005 * 1.0 = 50,000; one_r = 30 -> 1666.67 -> 1666
    out = sizing.size_position(entry_ref=600.0, stop=570.0, one_r=30.0,
                               risk_multiplier=1.0, settings=s)
    assert out.shares == 1666
    assert out.position_value == pytest.approx(1666 * 600.0)
    assert out.pct_book == pytest.approx(1666 * 600.0 / 10_000_000)
    assert out.risk_amount == pytest.approx(1666 * 30.0)


def test_whole_shares_only_never_fractional():
    out = sizing.size_position(100.0, 93.0, 7.0, 1.0, S())
    # 50,000 / 7 = 7142.857 -> 7142
    assert out.shares == 7142
    assert isinstance(out.shares, int)


def test_risk_amount_never_exceeds_the_budget():
    """The flooring direction matters: rounding UP would breach the risk limit."""
    s = S()
    for one_r in (7.0, 13.0, 31.0, 97.0, 333.0):
        out = sizing.size_position(1000.0, 1000.0 - one_r, one_r, 1.0, s)
        assert out.risk_amount <= s.risk_budget_full + 1e-9


def test_wider_stop_gives_fewer_shares_same_risk():
    """The whole point of risk-based sizing: volatility changes size, not risk."""
    s = S()
    tight = sizing.size_position(500.0, 490.0, 10.0, 1.0, s)
    wide = sizing.size_position(500.0, 450.0, 50.0, 1.0, s)
    assert tight.shares > wide.shares
    assert tight.risk_amount == pytest.approx(wide.risk_amount, rel=0.01)


# --------------------------------------------------------------- regime scaling
def test_neutral_regime_halves_the_size():
    s = S()
    full = sizing.size_position(600.0, 570.0, 30.0, 1.0, s)
    half = sizing.size_position(600.0, 570.0, 30.0, 0.5, s)
    assert half.shares == 833          # floor(25,000 / 30)
    assert half.shares == full.shares // 2 + (full.shares % 2)


def test_risk_off_gives_zero_shares_and_says_why():
    out = sizing.size_position(600.0, 570.0, 30.0, 0.0, S())
    assert out.shares == 0
    assert out.position_value == 0.0
    assert out.risk_amount == 0.0
    assert "regime_risk_off" in out.breach_flags


# -------------------------------------------------------------------- refusals
def test_stop_at_or_above_entry_is_refused_not_clamped():
    """one_r <= 0 would make shares infinite or negative. Refuse, do not clamp.

    Clamping would hide a signal bug behind a plausible-looking position size.
    """
    for one_r in (0.0, -5.0):
        out = sizing.size_position(100.0, 100.0, one_r, 1.0, S())
        assert out.shares == 0
        assert "invalid_one_r" in out.breach_flags


def test_missing_entry_reference_is_refused():
    out = sizing.size_position(None, None, None, 1.0, S())
    assert out.shares == 0
    assert "no_entry_reference" in out.breach_flags


def test_one_r_larger_than_the_whole_budget_gives_zero_not_one():
    """A single share risking more than the budget must not be rounded up to 1."""
    out = sizing.size_position(200_000.0, 100_000.0, 100_000.0, 1.0, S())
    assert out.shares == 0
    assert "one_r_exceeds_risk_budget" in out.breach_flags


# ------------------------------------------------------------------------ caps
def test_position_cap_is_flagged_not_enforced():
    """A tight stop can imply a position bigger than the per-name cap.

    The flag is the deliverable -- enforcement would silently resize and hide the
    fact that the setup implies more concentration than the book allows.
    """
    s = S(risk_pct=0.02)      # budget 200,000
    out = sizing.size_position(1000.0, 999.0, 1.0, 1.0, s)
    assert out.shares == 200_000
    assert out.pct_book > s.max_position_pct
    assert "max_position_pct" in out.breach_flags


def test_sector_cap_flags_only_the_marginal_names_in_rank_order():
    """Walking top-down means the best-ranked names in a hot sector stay clean."""
    s = S(sector_cap=0.20)
    cands = [
        {"sector": "Healthcare", "pct_book": 0.08, "breach_flags": []},
        {"sector": "Healthcare", "pct_book": 0.08, "breach_flags": []},
        {"sector": "Healthcare", "pct_book": 0.08, "breach_flags": []},  # cum 0.24 > 0.20
        {"sector": "Industrials", "pct_book": 0.05, "breach_flags": []},
    ]
    sizing.apply_sector_cap(cands, s)
    assert cands[0]["breach_flags"] == []
    assert cands[1]["breach_flags"] == []
    assert "sector_cap" in cands[2]["breach_flags"]
    assert cands[3]["breach_flags"] == []


def test_unmapped_sector_is_skipped_not_bucketed():
    """None sector must not accumulate into a shared pseudo-sector."""
    s = S(sector_cap=0.10)
    cands = [
        {"sector": None, "pct_book": 0.09, "breach_flags": []},
        {"sector": None, "pct_book": 0.09, "breach_flags": []},
    ]
    sizing.apply_sector_cap(cands, s)
    assert all(c["breach_flags"] == [] for c in cands), (
        "unmapped names were bucketed together and tripped the sector cap"
    )


# ------------------------------------------------------------ prospective heat
def test_prospective_heat_sums_risk_not_position_value():
    s = S()
    cands = [
        {"risk_amount": 25_000.0, "pct_book": 0.05, "sector": "A"},
        {"risk_amount": 25_000.0, "pct_book": 0.05, "sector": "A"},
        {"risk_amount": 10_000.0, "pct_book": 0.02, "sector": "B"},
    ]
    h = sizing.prospective_heat(cands, s)
    assert h["prospective_heat_pct"] == pytest.approx(0.6)      # 60,000 / 10,000,000
    assert h["candidate_count"] == 3
    assert h["max_sector"] == "A"
    assert h["max_sector_pct_book"] == pytest.approx(10.0)
    assert h["heat_breaches_cap"] is False


def test_prospective_heat_flags_a_breach():
    s = S(portfolio_heat_cap=0.005)
    h = sizing.prospective_heat([{"risk_amount": 100_000.0, "pct_book": 0.1, "sector": "A"}], s)
    assert h["heat_breaches_cap"] is True


def test_prospective_heat_names_itself_prospective():
    """The label guards against reading it as live exposure; no book is tracked."""
    h = sizing.prospective_heat([], S())
    assert "prospective" in h["note"].lower()
    assert h["candidate_count"] == 0

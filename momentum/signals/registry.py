"""The signal registry. Adding a cell means adding one import line here.

Order is the display order in the UI and the evaluation order in the scan. It runs
timing triggers before context so that, when a candidate's meta is inspected, the
reason it is on the list appears before the reason it is trending.
"""

from __future__ import annotations

from types import ModuleType

import polars as pl

from app.config import Settings

from . import donchian55, ma_crossover, pullback, squeeze, ts_momentum
from .base import SignalResult

SIGNALS: tuple[ModuleType, ...] = (
    ma_crossover,
    donchian55,
    squeeze,
    pullback,
    ts_momentum,
)

SIGNAL_NAMES: tuple[str, ...] = tuple(m.NAME for m in SIGNALS)
LABELS: dict[str, str] = {m.NAME: m.LABEL for m in SIGNALS}
TRADER_SHEET_SIGNALS: frozenset[str] = frozenset(m.NAME for m in SIGNALS if m.TRADER_SHEET)

# Cells that can qualify a name as a candidate on their own. ts_momentum is excluded
# because it is context: the spec labels it "trend confirmation; feeds conviction",
# and it fires for most of the strong-RS set by design. When any-signal qualified a
# candidate, the shortlist came out at 261 names -- effectively the entire strong-RS
# set -- because nearly every one of them passes a 90-day-return-positive test. A
# shortlist that long is not a shortlist, so a candidate now needs a real TRIGGER and
# ts_momentum only adds conviction on top.
TIMING_SIGNALS: frozenset[str] = frozenset(m.NAME for m in SIGNALS if m.TIMING)
CONTEXT_SIGNALS: frozenset[str] = frozenset(m.NAME for m in SIGNALS if not m.TIMING)

# Signal ids that older persisted scans may still carry, mapped to their current id.
#
# The squeeze cell was renamed from "vcp" because that name claimed a chart pattern it
# never checked. A recompute-scan rewrites the rows for the date it runs, but scans
# already stored for EARLIER dates keep the old id -- and those dates are still
# servable via /api/scan?trade_date=. Without this map they would render as a bare
# "vcp" tag through the label fallback, i.e. the exact user-facing claim the rename
# removed. Drop this once no pre-rename scan rows remain.
LEGACY_SIGNAL_NAMES: dict[str, str] = {"vcp": "squeeze"}


def canonical_name(name: str) -> str:
    """Current id for a possibly-legacy signal id read back from storage."""
    return LEGACY_SIGNAL_NAMES.get(name, name)


def label_for(name: str) -> str:
    """Display label for a signal id, tolerating ids from older stored scans."""
    return LABELS.get(canonical_name(name), canonical_name(name))


def evaluate_all(f: pl.DataFrame, s: Settings) -> dict[str, SignalResult]:
    """Every signal against one feature frame. Always returns a key per signal.

    Non-firing results are kept, not dropped: /api/snapshot shows why a name did NOT
    fire a cell, which is most of the value when deciding whether a near-miss is
    worth watching.
    """
    return {m.NAME: m.evaluate(f, s) for m in SIGNALS}


def fired_names(results: dict[str, SignalResult]) -> list[str]:
    return [name for name in SIGNAL_NAMES if results.get(name, {}).get("fired")]


def timing_fired(fired: list[str]) -> list[str]:
    """The firing cells that are actual triggers, in display order."""
    return [name for name in fired if name in TIMING_SIGNALS]


def is_candidate(fired: list[str]) -> bool:
    """A name qualifies only if at least one TIMING cell fired."""
    return bool(timing_fired(fired))


def is_trader_sheet(fired: list[str]) -> bool:
    return any(name in TRADER_SHEET_SIGNALS for name in fired)

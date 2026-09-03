"""The signal interface. Every timing signal is a module implementing `evaluate`.

CONTRACT
--------
    evaluate(f: pl.DataFrame, s: Settings) -> SignalResult

`f` is one security's feature frame (bars + indicator columns), date-sorted, with
the bar being scanned as the LAST row. A signal reads history through
features.value_at so a short frame degrades to None rather than raising.

FAIL CLOSED
-----------
A signal returns fired=False whenever any input it needs is None. That is not
defensive padding -- it is the correct answer. A missing SMA200 means we do not know
whether price is above it, and "we do not know" must never be reported as "yes".
Every guard below is written as an explicit None check for that reason, rather than
relying on comparisons against None (which raise) or on truthiness (where 0.0 and
None are indistinguishable).

ENTRY AND STOP
--------------
entry_ref is the last CLOSE, labelled "buy at next open" everywhere it surfaces.
This is a live end-of-day scan: the bar that fired the signal has closed, so the
earliest executable price is the next session's open. Pretending entry happens at
the signalling close is the single most common way a live scanner flatters itself.

stop is entry_ref - mult*ATR14, and one_r = entry_ref - stop, so one_r is always
mult*ATR14 for trend cells. The pullback cell overrides both (see its module).
"""

from __future__ import annotations

from typing import Any, Protocol, TypedDict

import polars as pl

from app.config import Settings


class SignalResult(TypedDict):
    fired: bool
    entry_ref: float | None
    stop: float | None
    one_r: float | None
    meta: dict[str, Any]


class Signal(Protocol):
    NAME: str
    TRADER_SHEET: bool

    def evaluate(self, f: pl.DataFrame, s: Settings) -> SignalResult: ...


def no_fire(reason: str, **extra: Any) -> SignalResult:
    """A non-firing result that says WHY, so the snapshot can explain a near-miss."""
    return {
        "fired": False,
        "entry_ref": None,
        "stop": None,
        "one_r": None,
        "meta": {"reason": reason, **extra},
    }


def fire(
    entry_ref: float, atr: float, atr_mult: float, **meta: Any
) -> SignalResult:
    """Build a firing result with the shared ATR risk scaffold."""
    stop = entry_ref - atr_mult * atr
    one_r = entry_ref - stop
    return {
        "fired": True,
        "entry_ref": entry_ref,
        "stop": stop,
        "one_r": one_r,
        "meta": {"atr_mult": atr_mult, "execution": "buy at next open", **meta},
    }


def fire_with_stop(entry_ref: float, stop: float, **meta: Any) -> SignalResult:
    """Firing result with an explicitly chosen stop (the pullback cell's swing low).

    Guards one_r > 0: a stop at or above entry would make shares = risk/one_r blow
    up or go negative, which sizing must never be handed.
    """
    one_r = entry_ref - stop
    if one_r <= 0:
        return no_fire("stop_not_below_entry", entry_ref=entry_ref, stop=stop)
    return {
        "fired": True,
        "entry_ref": entry_ref,
        "stop": stop,
        "one_r": one_r,
        "meta": {"execution": "buy at next open", **meta},
    }

"""Cell 4 -- SQUEEZE: volatility contraction followed by expansion.

WHAT THIS DETECTS, STATED PLAINLY
---------------------------------
Three measurable conditions:
    (a) ATR(14) has contracted to <= 0.7x its value `squeeze_lookback` bars ago
    (b) price breaks above the prior 20-bar high
    (c) on volume >= 1.5x the 20-bar median

That is contraction-then-expansion. It is NOT a successive-pullback pattern: nothing
here measures whether each pullback was shallower than the last, or whether volume
dried up between waves. This cell was previously labelled after a well-known named
pattern, which claimed structure it never checked; the name was wrong, so it changed.
The detection arithmetic did not.

Two consequences worth stating, unchanged from before:
a genuine multi-wave contraction that finished tightening more than
`squeeze_lookback` bars ago will be missed, and a plain low-volatility drift that
happens to break out will be caught.

FUTURE WORK
-----------
A true VCP cell -- one that measures successive pullback depths and inter-wave volume
decay, per Minervini's description -- is not implemented. It would be a separate
cell with its own detection logic, not a rename of this one. This is the only place
that pattern is referenced.

Thresholds are config (squeeze_atr_ratio, squeeze_lookback, squeeze_vol_mult) so the
definition can be tightened without editing this module.
"""

from __future__ import annotations

import polars as pl

from app.config import Settings

from .. import features as F
from .base import SignalResult, fire, no_fire

NAME = "squeeze"
TRADER_SHEET = False
# TIMING: does firing this alone qualify a name as a candidate? A context cell
# (TIMING=False) informs conviction only. See registry.timing_fired.
TIMING = True
LABEL = "Squeeze"


def evaluate(f: pl.DataFrame, s: Settings) -> SignalResult:
    close = F.value_at(f, "close")
    atr_now = F.value_at(f, "atr14")
    atr_then = F.value_at(f, "atr14", s.squeeze_lookback)
    vol = F.value_at(f, "volume")
    vol_med = F.value_at(f, "vol_med20")
    # 20-bar high EXCLUDING today, or the break test compares today against itself.
    prior_hi20 = F.value_at(f, "donch20_hi", 1)

    if None in (close, atr_now, atr_then, vol, vol_med, prior_hi20):
        return no_fire("insufficient_history")
    if atr_now <= 0 or atr_then <= 0:
        return no_fire("atr_not_positive")

    circuit = F.value_at(f, "circuit_flag")
    if circuit is not None and circuit >= 1.0:
        return no_fire("circuit_limit_day")

    # (a) contraction
    ratio = atr_now / atr_then
    if ratio > s.squeeze_atr_ratio:
        return no_fire(
            "no_volatility_contraction",
            atr_ratio=round(ratio, 3),
            required_max=s.squeeze_atr_ratio,
        )

    # (b) release
    if close <= prior_hi20:
        return no_fire(
            "no_break_of_20_high", close=close, prior_high_20=prior_hi20,
            atr_ratio=round(ratio, 3),
        )

    # (c) confirmation
    if vol_med <= 0:
        return no_fire("no_volume_baseline")
    vol_ratio = vol / vol_med
    if vol_ratio < s.squeeze_vol_mult:
        return no_fire(
            "volume_unconfirmed", vol_vs_median=round(vol_ratio, 2),
            required=s.squeeze_vol_mult, atr_ratio=round(ratio, 3),
        )

    return fire(
        close,
        atr_now,
        s.atr_stop_mult,
        atr_ratio=round(ratio, 3),
        atr_lookback=s.squeeze_lookback,
        prior_high_20=prior_hi20,
        vol_vs_median=round(vol_ratio, 2),
        label=LABEL,
        # Read by the API and surfaced in the UI. Names what this cell does NOT
        # check, so a fired squeeze is never read as a validated chart pattern.
        detects="contraction_then_expansion",
        successive_pullbacks_checked=False,
    )

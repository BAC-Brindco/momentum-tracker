"""Cell 3 -- Donchian-55 breakout with ATR clearance, volume confirmation, no circuit.

FOUR CONDITIONS, AND WHY EACH EARNS ITS PLACE
---------------------------------------------
1. Close is the highest CLOSE of the last 55 bars. On closes, not highs: a breakout
   that intraday-spiked through and closed back inside is a failed breakout, and
   using highs would count it as a success.

2. It clears the PRIOR 55-bar high by at least 0.25*ATR. The prior high excludes
   today (lag 1) -- comparing today's close against a window that already contains
   today is self-referential and always true at a new high. The ATR buffer is what
   separates a real break from a tick through a round number.

3. Volume >= 2x the 20-bar median volume. Median, not mean: one earnings-day spike
   drags a mean up enough to make every subsequent breakout look unconfirmed.
   Volume here is v_adj, the split-adjusted series, so a 1:10 split does not read as
   a 10x volume surge.

4. Not a circuit-limit day. A close locked at the upper band is not a price anyone
   could transact size at, and the "breakout" is an artefact of the band.
"""

from __future__ import annotations

import polars as pl

from app.config import Settings

from .. import features as F
from .base import SignalResult, fire, no_fire

NAME = "donchian55"
TRADER_SHEET = False
# TIMING: does firing this alone qualify a name as a candidate? A context cell
# (TIMING=False) informs conviction only. See registry.timing_fired.
TIMING = True
LABEL = "Breakout"


def evaluate(f: pl.DataFrame, s: Settings) -> SignalResult:
    close = F.value_at(f, "close")
    atr = F.value_at(f, "atr14")
    vol = F.value_at(f, "volume")
    vol_med = F.value_at(f, "vol_med20")
    # The prior window, explicitly lagged one bar so today is not in its own window.
    prior_hi = F.value_at(f, "donch55_hi", 1)

    if None in (close, atr, vol, vol_med, prior_hi):
        return no_fire("insufficient_history")
    if atr <= 0:
        return no_fire("atr_not_positive")

    circuit = F.value_at(f, "circuit_flag")
    if circuit is not None and circuit >= 1.0:
        return no_fire("circuit_limit_day")

    # Condition 1: highest close of the last `donchian_long` bars.
    closes = f["close"].to_list()[-s.donchian_long :]
    if len(closes) < s.donchian_long:
        return no_fire("insufficient_history")
    if any(c is None for c in closes):
        return no_fire("gap_in_close_history")
    if close < max(closes) - 1e-12:
        return no_fire("not_highest_close_55", close=close, max55=max(closes))

    # Condition 2: clearance over the PRIOR 55-bar high.
    required = prior_hi + s.donch_atr_clearance * atr
    if close < required:
        return no_fire(
            "clearance_insufficient",
            close=close,
            prior_high_55=prior_hi,
            required=round(required, 4),
            short_by_atr=round((required - close) / atr, 3),
        )

    # Condition 3: volume confirmation.
    if vol_med <= 0:
        return no_fire("no_volume_baseline")
    vol_ratio = vol / vol_med
    if vol_ratio < s.donch_vol_mult:
        return no_fire(
            "volume_unconfirmed", vol_vs_median=round(vol_ratio, 2),
            required=s.donch_vol_mult,
        )

    return fire(
        close,
        atr,
        s.atr_stop_mult,
        prior_high_55=prior_hi,
        clearance_atr=round((close - prior_hi) / atr, 3),
        vol_vs_median=round(vol_ratio, 2),
        label=LABEL,
    )

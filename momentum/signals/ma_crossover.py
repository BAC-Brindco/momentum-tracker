"""Cell 1 -- SMA20 crosses above SMA100, with close above SMA200.

The CROSS is the event, not the state. `sma20 > sma100` is true for months after a
crossover; firing on the state would re-list the same name every day until the trend
broke, and the shortlist would fill with stale entries whose real entry was 40 bars
ago at a much lower price. So we require sma20 <= sma100 on the PREVIOUS bar and
sma20 > sma100 on this one.

The SMA200 filter is a regime check on the individual name: a fast-over-slow cross
inside a downtrend is a bounce, not a trend start.
"""

from __future__ import annotations

import polars as pl

from app.config import Settings

from .. import features as F
from .base import SignalResult, fire, no_fire

NAME = "ma_crossover"
TRADER_SHEET = False
# TIMING: does firing this alone qualify a name as a candidate? A context cell
# (TIMING=False) informs conviction only. See registry.timing_fired.
TIMING = True
LABEL = "MA cross"


def evaluate(f: pl.DataFrame, s: Settings) -> SignalResult:
    close = F.value_at(f, "close")
    sma20_now, sma20_prev = F.value_at(f, "sma20"), F.value_at(f, "sma20", 1)
    sma100_now, sma100_prev = F.value_at(f, "sma100"), F.value_at(f, "sma100", 1)
    sma200 = F.value_at(f, "sma200")
    atr = F.value_at(f, "atr14")

    if None in (close, sma20_now, sma20_prev, sma100_now, sma100_prev, sma200, atr):
        return no_fire("insufficient_history")
    if atr <= 0:
        return no_fire("atr_not_positive")

    crossed = sma20_prev <= sma100_prev and sma20_now > sma100_now
    if not crossed:
        return no_fire(
            "no_cross_on_last_bar",
            sma20_over_sma100=sma20_now > sma100_now,
            gap_pct=round(100.0 * (sma20_now / sma100_now - 1.0), 3),
        )
    if not close > sma200:
        return no_fire("close_below_sma200", close=close, sma200=sma200)

    return fire(
        close,
        atr,
        s.atr_stop_mult,
        sma20=sma20_now,
        sma100=sma100_now,
        sma200=sma200,
        label=LABEL,
    )

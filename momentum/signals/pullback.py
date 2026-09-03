"""Cell 5 -- the dip-buyer. Mean reversion INSIDE an uptrend. trader_sheet=True.

This is the one cell that buys weakness, so it is the one cell where the trend
filter does the heavy lifting. Four conditions:

1. close > SMA200 AND SMA200 is RISING (above its value 20 bars ago). "Above the
   200" alone is not enough -- price sits above a falling 200DMA all the way down
   the right shoulder of a top. The slope test is what makes this a pullback in an
   uptrend rather than a bounce in a downtrend.

2. A recent 5-day low within ~2% of a rising SMA20 or SMA50. The pullback must have
   reached support, not merely paused. Either MA qualifies: fast movers pull back to
   the 20, slower trends to the 50, and requiring a specific one would just select
   for trend speed.

3. RSI(2) crossing UP through 10 -- below 10 on the previous bar, above it now. The
   cross is the trigger, not the level. RSI(2) < 10 can persist for several bars
   while price keeps falling; buying the first day of that is buying a knife. The
   upturn is the evidence that the selling has stopped.

4. Stop below the swing low (the 5-day low less a small ATR buffer), NOT
   entry - 2*ATR. A dip entry is already near support, so a fixed 2-ATR stop would
   sit far below the structure that justifies the trade and quietly triple the
   position size. Falls back to entry - 1.5*ATR when the swing low is unusable.

SMA50 is computed locally: it is used only here, so it does not earn a column in
every feature frame.
"""

from __future__ import annotations

import polars as pl

from app.config import Settings

from .. import features as F
from .. import indicators as ind
from .base import SignalResult, fire, fire_with_stop, no_fire

NAME = "pullback"
TRADER_SHEET = True
# TIMING: does firing this alone qualify a name as a candidate? A context cell
# (TIMING=False) informs conviction only. See registry.timing_fired.
TIMING = True
LABEL = "Pullback"
SMA_MID_FAST = 50


def evaluate(f: pl.DataFrame, s: Settings) -> SignalResult:
    close = F.value_at(f, "close")
    atr = F.value_at(f, "atr14")
    sma20 = F.value_at(f, "sma20")
    sma200_now = F.value_at(f, "sma200")
    sma200_then = F.value_at(f, "sma200", s.slope_lookback)
    rsi2_now, rsi2_prev = F.value_at(f, "rsi2"), F.value_at(f, "rsi2", 1)

    if None in (close, atr, sma20, sma200_now, sma200_then, rsi2_now, rsi2_prev):
        return no_fire("insufficient_history")
    if atr <= 0:
        return no_fire("atr_not_positive")

    # (1) above a RISING 200DMA
    if close <= sma200_now:
        return no_fire("close_below_sma200", close=close, sma200=sma200_now)
    if sma200_now <= sma200_then:
        return no_fire(
            "sma200_not_rising", sma200=sma200_now, sma200_20_bars_ago=sma200_then
        )

    # (3) RSI(2) crossing up through the trigger -- checked before the support test
    # because it is the cheapest disqualifier and most names fail it.
    if not (rsi2_prev < s.pullback_rsi_trigger <= rsi2_now):
        return no_fire(
            "no_rsi2_upturn",
            rsi2=round(rsi2_now, 2),
            rsi2_prev=round(rsi2_prev, 2),
            trigger=s.pullback_rsi_trigger,
        )

    # (2) a recent 5-day low near a rising fast MA
    lows = [v for v in f["low"].to_list()[-s.pullback_low_lookback :] if v is not None]
    if len(lows) < s.pullback_low_lookback:
        return no_fire("insufficient_low_history")
    swing_low = min(lows)

    sma50_series = ind.sma(f["close"], SMA_MID_FAST)
    sma50_now = sma50_series.to_list()[-1]
    sma50_then = (
        sma50_series.to_list()[-1 - s.slope_lookback]
        if f.height > s.slope_lookback
        else None
    )
    sma20_then = F.value_at(f, "sma20", s.slope_lookback)

    near: list[str] = []
    if sma20_then is not None and sma20 > sma20_then:
        if abs(swing_low / sma20 - 1.0) <= s.pullback_sma_tolerance:
            near.append("sma20")
    if sma50_now is not None and sma50_then is not None and sma50_now > sma50_then:
        if abs(swing_low / sma50_now - 1.0) <= s.pullback_sma_tolerance:
            near.append("sma50")

    if not near:
        return no_fire(
            "swing_low_not_at_rising_support",
            swing_low=swing_low,
            sma20=sma20,
            sma50=sma50_now,
            tolerance=s.pullback_sma_tolerance,
        )

    # (4) stop below the swing low, with an ATR buffer so a one-tick undercut of the
    # low does not stop us out of an otherwise intact setup.
    stop = swing_low - 0.25 * atr
    result = fire_with_stop(
        close,
        stop,
        swing_low=swing_low,
        support=near,
        rsi2=round(rsi2_now, 2),
        rsi2_prev=round(rsi2_prev, 2),
        sma200_rising=True,
        stop_basis="swing_low_less_0.25atr",
        label=LABEL,
    )
    if result["fired"]:
        return result

    # Swing low sat at or above the close (possible when the low is today's and the
    # close is the day's bottom). Fall back to the ATR stop the spec names.
    return fire(
        close,
        atr,
        s.pullback_atr_stop_mult,
        swing_low=swing_low,
        support=near,
        rsi2=round(rsi2_now, 2),
        stop_basis="entry_less_1.5atr_fallback",
        label=LABEL,
    )

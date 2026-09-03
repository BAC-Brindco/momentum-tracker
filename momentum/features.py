"""Per-security feature frames: bars plus every indicator column, computed once.

WHY ONE FRAME PER SECURITY RATHER THAN COLUMNS ON A BIG PANEL
------------------------------------------------------------
Rolling windows must never span a security boundary. On a stacked panel a single
`rolling_mean(200)` silently averages the last bars of ADANIENT into the first bars
of ADANIGREEN, and the result looks entirely plausible -- a wrong SMA200 is still a
number in the right range. Splitting by ISIN first makes that class of bug
impossible rather than merely unlikely.

WHY SIGNALS RECEIVE THE WHOLE FRAME
-----------------------------------
Each signal needs different lags: the MA cross needs two bars of SMA20 and SMA100,
Donchian needs the 55-high EXCLUDING today, the squeeze cell needs ATR from 20
bars ago. Handing signals a pre-flattened dict of "latest values" would mean guessing every lag in
advance and adding a field each time a signal changes. They get the frame and index
into it themselves.

REQUIRED HISTORY
----------------
The binding constraint is the 252-bar 52-week high, then SMA200 plus its 20-bar
rising test (220). A security with fewer bars than `min_history_bars` is dropped
from the scan -- it is a recent listing, and the honest answer is "not enough
history", never a 52-week high computed from 40 days.
"""

from __future__ import annotations

import polars as pl

from app.config import Settings, get_settings

from . import indicators as ind

# Columns every feature frame carries beyond the raw bars.
FEATURE_COLS = [
    "sma20", "sma100", "sma200",
    "atr14", "rsi14", "rsi2", "adx14",
    "donch55_hi", "donch55_lo", "donch20_hi", "donch20_lo",
    "high52", "rvol126", "vol_med20", "chandelier",
    "macd", "macd_signal", "macd_hist",
]


def bars_required(s: Settings) -> int:
    """Calendar depth to load so every indicator has a full window at the last bar."""
    return max(
        s.high52_lookback,
        s.ma_slow + s.slope_lookback,
        s.squeeze_lookback + s.donchian_short,
        s.rs_lookback + s.rs_skip,
        s.rvol_lookback,
        s.donchian_long,
        2 * s.adx_period,
    ) + 40  # slack for holidays and the odd missing bar


def compute_features(bars: pl.DataFrame, settings: Settings | None = None) -> pl.DataFrame:
    """Add all indicator columns to ONE security's bars. Input must be date-sorted."""
    s = settings or get_settings()
    if bars.height == 0:
        return bars

    high, low, close = bars["high"], bars["low"], bars["close"]
    volume = bars["volume"]

    out = bars.with_columns(
        [
            ind.sma(close, s.ma_fast).alias("sma20"),
            ind.sma(close, s.ma_mid).alias("sma100"),
            ind.sma(close, s.ma_slow).alias("sma200"),
            ind.atr(high, low, close, s.atr_period).alias("atr14"),
            ind.rsi(close, s.rsi_period).alias("rsi14"),
            ind.rsi(close, s.rsi_fast_period).alias("rsi2"),
            ind.adx(high, low, close, s.adx_period).alias("adx14"),
            ind.donchian_high(high, s.donchian_long).alias("donch55_hi"),
            ind.donchian_low(low, s.donchian_long).alias("donch55_lo"),
            ind.donchian_high(high, s.donchian_short).alias("donch20_hi"),
            ind.donchian_low(low, s.donchian_short).alias("donch20_lo"),
            # 52-week high on CLOSE, per the spec: an intraday spike high is not a
            # level the stock ever closed above, so proximity to it overstates
            # breakout readiness.
            ind.rolling_max(close, s.high52_lookback).alias("high52"),
            ind.realized_vol(close, s.rvol_lookback).alias("rvol126"),
            ind.rolling_median(volume, s.donchian_short).alias("vol_med20"),
        ]
    )
    macd_line, macd_sig, macd_hist = ind.macd(
        close, s.macd_fast, s.macd_slow, s.macd_signal
    )
    out = out.with_columns(
        [macd_line.alias("macd"), macd_sig.alias("macd_signal"), macd_hist.alias("macd_hist")]
    )

    # Chandelier exit: running high over the Donchian-55 window less 3*ATR. Display
    # only -- it is a trailing reference, not the initial stop.
    return out.with_columns(
        (pl.col("donch55_hi") - s.chandelier_atr_mult * pl.col("atr14")).alias("chandelier")
    )


def split_and_compute(
    bars: pl.DataFrame, settings: Settings | None = None
) -> dict[str, pl.DataFrame]:
    """Partition a multi-security bar frame by ISIN and compute features for each.

    Securities with insufficient history are omitted from the result entirely, so a
    caller cannot accidentally read a half-warmed indicator.
    """
    s = settings or get_settings()
    if bars.height == 0:
        return {}

    frames: dict[str, pl.DataFrame] = {}
    for (isin,), grp in bars.partition_by("isin", as_dict=True).items():
        if grp.height < s.min_history_bars:
            continue
        frames[isin] = compute_features(grp.sort("trade_date"), s)
    return frames


def latest_row(f: pl.DataFrame) -> dict:
    """The last bar as a plain dict, for the parts that only need current values."""
    return f.tail(1).to_dicts()[0]


def value_at(f: pl.DataFrame, col: str, lag: int = 0) -> float | None:
    """Column value `lag` bars before the last bar. None when out of range or null.

    Signals index history through this rather than raw slicing so an off-by-one or a
    short frame degrades to None -- which fails the signal closed -- instead of
    raising or silently wrapping around to the other end of the series.
    """
    idx = f.height - 1 - lag
    if idx < 0 or col not in f.columns:
        return None
    v = f[col][idx]
    return None if v is None else float(v)

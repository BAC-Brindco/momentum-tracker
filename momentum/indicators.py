"""Indicators. Pure functions over polars Series -- no DB, no config, no I/O.

WILDER SMOOTHING IS NOT AN EMA WITH span=n
------------------------------------------
ATR, RSI and ADX all use Wilder's smoothing, which is an EWMA with alpha = 1/n. The
common mistake is ewm_mean(span=n), whose alpha is 2/(n+1) -- for n=14 that is
0.1333 vs Wilder's 0.0714, nearly double the responsiveness. It looks plausible on a
chart and quietly makes every ATR-derived stop too tight. We use alpha=1/n
explicitly, with a simple mean over the first n values as the seed, which is the
standard Wilder initialisation.

WHY THE SEED MATTERS
--------------------
An unseeded EWMA converges to the right answer but takes ~4n bars to get there. With
252-bar windows that is invisible on a chart and material in a stop, so the first
value is a plain mean and the recursion starts from it -- matching the reference
implementation trading platforms use.

All functions return a Series the same length as the input, left-padded with nulls
where there is not enough history. Never zero-padded: zero is a number that signals
will happily compare against, whereas null propagates and disqualifies the bar.
"""

from __future__ import annotations

import polars as pl

__all__ = [
    "wilder_smooth",
    "true_range",
    "atr",
    "rsi",
    "adx",
    "sma",
    "donchian_high",
    "donchian_low",
    "realized_vol",
    "rolling_max",
    "rolling_min",
    "rolling_median",
    "pct_change_skip",
    "ema",
    "macd",
]


def _f(s: pl.Series) -> pl.Series:
    return s.cast(pl.Float64)


def wilder_smooth(values: pl.Series, period: int) -> pl.Series:
    """EWMA with alpha = 1/period, seeded with the mean of the first `period` values.

    An explicit loop rather than ewm_mean: polars has no "seed the EWMA with this
    value" option, and the seed is the whole point (see module docstring).
    """
    n = len(values)
    out: list[float | None] = [None] * n
    if n < period or period < 1:
        return pl.Series(values.name, out, dtype=pl.Float64)

    vals = _f(values).to_list()
    window = vals[:period]
    if any(v is None for v in window):
        return pl.Series(values.name, out, dtype=pl.Float64)

    prev = sum(window) / period
    out[period - 1] = prev

    inv = 1.0 / period
    for i in range(period, n):
        v = vals[i]
        if v is None:
            out[i] = None
            continue
        prev = prev + inv * (v - prev)
        out[i] = prev
    return pl.Series(values.name, out, dtype=pl.Float64)


def true_range(high: pl.Series, low: pl.Series, close: pl.Series) -> pl.Series:
    """max(h-l, abs(h-prev_close), abs(l-prev_close)). First bar is null, not h-l.

    Using h-l for the first bar is a common shortcut that understates the seed and
    biases the whole ATR series low for the first `period` bars.
    """
    prev_close = _f(close).shift(1)
    h, l = _f(high), _f(low)
    df = pl.DataFrame(
        {"a": h - l, "b": (h - prev_close).abs(), "c": (l - prev_close).abs()}
    )
    tr = df.select(pl.max_horizontal("a", "b", "c").alias("tr"))["tr"]
    return pl.Series("tr", [None] + tr.to_list()[1:], dtype=pl.Float64)


def atr(high: pl.Series, low: pl.Series, close: pl.Series, period: int = 14) -> pl.Series:
    tr = true_range(high, low, close)
    # TR[0] is null by construction, so the Wilder seed must start from TR[1].
    seeded = wilder_smooth(pl.Series("tr", tr.to_list()[1:], dtype=pl.Float64), period)
    return pl.Series("atr", [None] + seeded.to_list(), dtype=pl.Float64)


def rsi(close: pl.Series, period: int = 14) -> pl.Series:
    """Wilder RSI. Returns 100 when the window has no losses -- not a divide-by-zero."""
    c = _f(close)
    delta = (c - c.shift(1)).to_list()
    gain = pl.Series("g", [None if d is None else max(d, 0.0) for d in delta], dtype=pl.Float64)
    loss = pl.Series("l", [None if d is None else max(-d, 0.0) for d in delta], dtype=pl.Float64)

    avg_gain = wilder_smooth(pl.Series("g", gain.to_list()[1:], dtype=pl.Float64), period)
    avg_loss = wilder_smooth(pl.Series("l", loss.to_list()[1:], dtype=pl.Float64), period)

    out: list[float | None] = [None]
    for g, ls in zip(avg_gain.to_list(), avg_loss.to_list()):
        if g is None or ls is None:
            out.append(None)
        elif ls == 0.0:
            # A perfectly flat series has no gains and no losses. Calling that 100
            # would mark every dead stock as maximally overbought.
            out.append(100.0 if g > 0 else 50.0)
        else:
            rs_ = g / ls
            out.append(100.0 - (100.0 / (1.0 + rs_)))
    return pl.Series("rsi", out, dtype=pl.Float64)


def adx(high: pl.Series, low: pl.Series, close: pl.Series, period: int = 14) -> pl.Series:
    """Wilder ADX: directional movement -> smoothed DI -> DX -> smoothed DX.

    ADX needs about 2*period bars before its first value: `period` to smooth DM and
    TR, then another `period` to smooth DX. That is why min_history_bars is generous.
    """
    h, l = _f(high).to_list(), _f(low).to_list()
    n = len(h)
    plus_dm: list[float | None] = [None]
    minus_dm: list[float | None] = [None]
    for i in range(1, n):
        if h[i] is None or h[i - 1] is None or l[i] is None or l[i - 1] is None:
            plus_dm.append(None)
            minus_dm.append(None)
            continue
        up, down = h[i] - h[i - 1], l[i - 1] - l[i]
        # Only the LARGER move counts, and only if positive, so an inside bar scores
        # zero on both sides. Scoring both is the classic ADX bug and it inflates
        # apparent trend strength on chop.
        plus_dm.append(up if (up > down and up > 0) else 0.0)
        minus_dm.append(down if (down > up and down > 0) else 0.0)

    tr = true_range(high, low, close)
    tr_s = wilder_smooth(pl.Series("tr", tr.to_list()[1:], dtype=pl.Float64), period).to_list()
    pdm_s = wilder_smooth(pl.Series("p", plus_dm[1:], dtype=pl.Float64), period).to_list()
    mdm_s = wilder_smooth(pl.Series("m", minus_dm[1:], dtype=pl.Float64), period).to_list()

    dx: list[float | None] = []
    for t, p, m in zip(tr_s, pdm_s, mdm_s):
        if t is None or p is None or m is None or t == 0:
            dx.append(None)
            continue
        di_p, di_m = 100.0 * p / t, 100.0 * m / t
        denom = di_p + di_m
        dx.append(None if denom == 0 else 100.0 * abs(di_p - di_m) / denom)

    # Wilder-smooth DX -- but the seed must be the mean of the first `period` NON-NULL
    # DX values. DX is null until TR/DM are themselves smoothed, so a naive seed
    # would average nulls and return nothing at all.
    first = next((i for i, v in enumerate(dx) if v is not None), None)
    out: list[float | None] = [None] * (len(dx) + 1)
    if first is not None:
        tail = pl.Series("dx", dx[first:], dtype=pl.Float64)
        for i, v in enumerate(wilder_smooth(tail, period).to_list()):
            out[first + i + 1] = v
    return pl.Series("adx", out, dtype=pl.Float64)


def sma(values: pl.Series, period: int) -> pl.Series:
    return _f(values).rolling_mean(window_size=period, min_samples=period)


def rolling_max(values: pl.Series, period: int) -> pl.Series:
    return _f(values).rolling_max(window_size=period, min_samples=period)


def rolling_min(values: pl.Series, period: int) -> pl.Series:
    return _f(values).rolling_min(window_size=period, min_samples=period)


def rolling_median(values: pl.Series, period: int) -> pl.Series:
    return _f(values).rolling_median(window_size=period, min_samples=period)


def donchian_high(high: pl.Series, period: int) -> pl.Series:
    return rolling_max(high, period)


def donchian_low(low: pl.Series, period: int) -> pl.Series:
    return rolling_min(low, period)


def realized_vol(close: pl.Series, period: int = 126, annualize: bool = False) -> pl.Series:
    """Stdev of daily LOG returns over `period` bars. Sample stdev (ddof=1)."""
    c = _f(close)
    logret = (c / c.shift(1)).log()
    out = logret.rolling_std(window_size=period, min_samples=period, ddof=1)
    if annualize:
        out = out * (252**0.5)
    return out


def ema(values: pl.Series, span: int) -> pl.Series:
    """Standard exponential moving average, alpha = 2/(span+1).

    NOT Wilder smoothing. This is the deliberate exception in this module: ATR, RSI
    and ADX use alpha = 1/n because that is how Wilder defined them, but MACD was
    defined by Appel on conventional EMAs, and using Wilder's slower alpha here would
    produce a line that looks like MACD and crosses at different times. The two
    smoothers coexist on purpose; see the module docstring for the Wilder side.
    """
    return _f(values).ewm_mean(span=span, adjust=False, ignore_nulls=True)


def macd(
    close: pl.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pl.Series, pl.Series, pl.Series]:
    """(macd, signal, histogram) on the conventional 12/26/9 parameters.

    macd      = EMA(fast) - EMA(slow)
    signal    = EMA(signal) of macd
    histogram = macd - signal

    The first `slow` bars are nulled out. An unseeded EWMA returns a value from bar
    one, but until the slow span has filled it is an average of far too little data --
    and a MACD that crosses zero in its first fortnight is an artefact of warm-up, not
    a signal.
    """
    c = _f(close)
    line = ema(c, fast) - ema(c, slow)
    sig = ema(line, signal)
    hist = line - sig

    n = len(c)
    warm = min(slow, n)
    mask = [None] * warm + [1.0] * max(0, n - warm)
    keep = pl.Series("k", mask, dtype=pl.Float64)
    return (
        (line * keep).rename("macd"),
        (sig * keep).rename("macd_signal"),
        (hist * keep).rename("macd_hist"),
    )


def pct_change_skip(close: pl.Series, lookback: int, skip: int = 0) -> pl.Series:
    """Return over `lookback` bars ending `skip` bars ago.

    Momentum measured to yesterday's close buys one-day spikes; skipping the last
    week is the standard fix and is what the RS score uses.
    """
    c = _f(close)
    end = c.shift(skip)
    start = c.shift(skip + lookback)
    return (end / start) - 1.0

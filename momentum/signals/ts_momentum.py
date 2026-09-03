"""Cell 2 -- time-series momentum. CONTEXT, not a timing trigger.

90-day return skipping the last 5 days > 0. This is deliberately a low bar: its job
is trend confirmation feeding conviction, not selecting an entry day. It will fire
for a large share of the strong-RS set, which is correct -- a name with high
cross-sectional RS and negative 90-day absolute momentum is the interesting
exception, and this cell exists to surface that contradiction rather than to be rare.

It still carries the standard ATR scaffold so the shared sizing path treats it like
any other cell, but a candidate that fires ONLY this signal is a watch item, not a
trade. The conviction score handles that: one signal contributes 2 points of 10.
"""

from __future__ import annotations

import polars as pl

from app.config import Settings

from .. import features as F
from .. import indicators as ind
from .base import SignalResult, fire, no_fire

NAME = "ts_momentum"
TRADER_SHEET = False
# TIMING: does firing this alone qualify a name as a candidate? A context cell
# (TIMING=False) informs conviction only. See registry.timing_fired.
TIMING = False
LABEL = "TS mom"


def evaluate(f: pl.DataFrame, s: Settings) -> SignalResult:
    close = F.value_at(f, "close")
    atr = F.value_at(f, "atr14")
    if close is None or atr is None or atr <= 0:
        return no_fire("insufficient_history")

    need = s.ts_momentum_lookback + s.rs_skip + 1
    if f.height < need:
        return no_fire("insufficient_history", need=need, have=f.height)

    ret = ind.pct_change_skip(
        f["close"], lookback=s.ts_momentum_lookback, skip=s.rs_skip
    ).to_list()[-1]
    if ret is None:
        return no_fire("return_undefined")

    if ret <= 0:
        return no_fire("momentum_not_positive", ret_90d_skip5=round(ret, 4))

    return fire(
        close,
        atr,
        s.atr_stop_mult,
        ret_90d_skip5=round(ret, 4),
        lookback=s.ts_momentum_lookback,
        skip=s.rs_skip,
        label=LABEL,
        context_only=True,
    )

"""Conviction 0-10. Transparent, config-weighted, and it shows its arithmetic.

    score = 2.0 * n_signals_fired
          + 3.0 * rs_pctile
          + 1.5 * (within 3% of the 52-week high)
          + 1.0 * pead_flag            <- always 0: no earnings feed exists
          - 1.0 * extended_flag        <- close > 4 ATR above SMA20
    clamped to [0, 10]

WHY IT RETURNS THE BREAKDOWN
----------------------------
A single number nobody can decompose gets ignored the first time it disagrees with
the chart. `components` carries each term's contribution so the snapshot can show
"7.5 = 4.0 signals + 2.8 RS + 1.5 near-high - 0.8 extended" and you can argue with
the specific term rather than the score.

PEAD IS PRESENT AND ALWAYS ZERO
-------------------------------
There is no earnings/results feed in this database. silver.corp_action_event carries
AGM and EGM, which are MEETING dates, not results dates -- treating them as earnings
would be fabrication, and the PEAD term would then be driven by noise. The term is
wired with its config weight so that pointing config.earnings_table at a real feed
activates it, and until then it contributes exactly nothing.

The maximum reachable score today is therefore 2*5 + 3 + 1.5 = 14.5 before clamping,
so 10 is genuinely attainable by a name firing 3+ cells with top RS near its high.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings, get_settings


@dataclass(frozen=True)
class Conviction:
    score: float
    components: dict[str, float]
    flags: dict[str, bool]

    def to_api(self) -> dict:
        return {
            "score": self.score,
            "components": self.components,
            "flags": self.flags,
        }


def compute(
    n_signals: int,
    rs_pctile: float | None,
    dist_52w_high: float | None,
    extension_atr: float | None,
    pead_flag: bool = False,
    settings: Settings | None = None,
) -> Conviction:
    s = settings or get_settings()

    # An unmeasurable RS contributes nothing rather than a guessed midpoint. Scoring
    # a name we cannot rank as average would let it outrank names we CAN rank badly.
    rs = rs_pctile if rs_pctile is not None else 0.0

    near_high = (
        dist_52w_high is not None
        and dist_52w_high >= -s.conv_near52w_threshold
    )
    extended = (
        extension_atr is not None and extension_atr > s.extension_atr_mult
    )

    components = {
        "signals": s.conv_w_signals * n_signals,
        "rs": s.conv_w_rs * rs,
        "near_52w_high": s.conv_w_near52w if near_high else 0.0,
        "pead": s.conv_w_pead if pead_flag else 0.0,
        "extended": -s.conv_w_extended if extended else 0.0,
    }
    raw = sum(components.values())
    score = max(0.0, min(10.0, raw))

    return Conviction(
        score=round(score, 2),
        components={k: round(v, 3) for k, v in components.items()},
        flags={
            "near_52w_high": bool(near_high),
            "extended": bool(extended),
            "pead": bool(pead_flag),
            "rs_measurable": rs_pctile is not None,
            "clamped": raw != score,
        },
    )

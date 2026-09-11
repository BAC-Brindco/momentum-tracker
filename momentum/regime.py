"""Regime: is this a market to press risk in, halve it, or stand aside?

THREE INPUTS, ONE OF WHICH DOES NOT EXIST HERE
---------------------------------------------
The spec asks for index-vs-200DMA, breadth, and India VIX. This database has the
first two. It has no India VIX level: the only INDIAVIX rows are FUTIVX -- VIX
FUTURES, a product NSE delisted in 2015, with coverage 2014-02 to 2015-04 at
contract level. A futures price from eleven years ago is not a current VIX, and
synthesizing a level from realized vol would be inventing the input the rule is
supposed to test independently.

So the mapping below runs on trend + breadth, and every VIX branch is written and
inert, guarded on `vix is not None`. Set vix_table/vix_symbol in config and the
branches activate with no change here. vix_status is reported to the API as
"unavailable" so the UI states the absence instead of rendering an empty box.

HOW THE INPUTS COMBINE IS AN OPEN QUESTION
-----------------------------------------
Trend and breadth are two different claims about the same market and they routinely
disagree. Whether disagreement should degrade toward neutral, average out, or let
either input veto is NOT settled here and is not settleable by argument -- it needs a
regime backtest, which this app does not have.

So the combination rule is a named, selectable policy (settings.regime_policy) rather
than a hardcoded opinion:

    "min"   DEFAULT. Extremes require the inputs to AGREE; any disagreement degrades
            to neutral. This reproduces the behaviour the app shipped with.
    "blend" Average the per-input scores, so a strong input can offset a weak one.
    "veto"  Elementwise min: any single risk_off input forces risk_off.

Choosing between them RELOCATES the arbitrariness rather than removing it. "veto" is
not more rigorous for being more conservative; it is a different untested assumption,
and its banding thresholds (like "blend"'s) are unvalidated round numbers.

BENCHMARK IS A PROXY
--------------------
NIFTYBEES, the NIFTY 50 ETF -- see config for why no true index series is available.
It is an ETF, so loader.load_benchmark deliberately bypasses the universe gate, and
its NAV premium/discount is an error term that WIDENS UNDER STRESS -- i.e. it is
largest exactly at the risk-off boundary the regime call most needs to read
correctly. That is reported (benchmark_is_proxy) rather than corrected for, because
correcting for it would require the index level we do not have.

WHY BREADTH USES THE GATED SET
------------------------------
"% of the gated universe above its SMA200" is breadth among things we would actually
trade. Measuring it across all 4,065 ISINs in gold would let suspended and illiquid
names swing the number, and breadth would stop describing our own opportunity set.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import polars as pl
import structlog

from app.config import Settings, get_settings

from . import indicators as ind

log = structlog.get_logger(__name__)

RISK_MULTIPLIER = {"risk_on": 1.0, "neutral": 0.5, "risk_off": 0.0}

POLICIES = ("min", "blend", "veto")

# Ordering for the elementwise-min ("veto") policy: weakest first.
_ORDER = {"risk_off": 0, "neutral": 1, "risk_on": 2}
# Scores for the averaging ("blend") policy.
_SCORE = {"risk_off": 0.0, "neutral": 0.5, "risk_on": 1.0}


def benchmark_caveat(s: Settings) -> str | None:
    """One sentence on why the benchmark reading may be wrong, or None if it is real.

    Returns None once BENCHMARK_IS_PROXY is false, so pointing BENCHMARK at a genuine
    index series removes the caveat from the API and the UI with no code change.
    """
    if not s.benchmark_is_proxy:
        return None
    return (
        f"{s.benchmark} is an ETF proxy, not the index. Its NAV premium/discount "
        "widens under stress, so it can overstate index weakness precisely at the "
        "risk-off boundary. A real index series is preferred."
    )


def verdict_trend(index_vs: float | None, index_rising: bool | None) -> str | None:
    """What the index leg alone says. None when it cannot be measured.

    Thresholds are exactly those the shipped rule used: above AND rising is risk_on,
    at-or-below is risk_off, above-but-not-rising is neutral.
    """
    if index_vs is None:
        return None
    if index_vs > 0 and index_rising is True:
        return "risk_on"
    if index_vs <= 0:
        return "risk_off"
    return "neutral"


def verdict_breadth(breadth_pct: float | None) -> str | None:
    """What the breadth leg alone says. Bands are the shipped 50 / 40 cut-offs."""
    if breadth_pct is None:
        return None
    if breadth_pct > 50.0:
        return "risk_on"
    if breadth_pct < 40.0:
        return "risk_off"
    return "neutral"


# How the VIX card is coloured. Percentile-based, and the bands are NOT a fourth
# set of numbers invented for the UI: `extreme` is exactly s.vix_extreme_pctile, the
# same threshold that gates risk_on off and can force risk_off in every policy below.
# So the colour on screen and the effect on position size come from one number, and
# retuning that number moves both together.
#
# WHY THE LOW TAIL IS NOT GREEN
# -----------------------------
# There are three bands, not four, and the bottom one is deliberately unremarkable
# rather than reassuring. A depressed VIX is not evidence of a calm market -- it is
# the condition under which a gap happens without warning, and 2018-02 and 2024-08
# are the expensive reminders. Colouring it green would read as "size up", which is a
# recommendation this app has no basis to make and which regime.py's own rule
# explicitly refuses: only the HIGH tail feeds the risk decision (see _vix_level).
#
# So: grey below, amber in the upper-middle, red in the tail that actually changes
# behaviour. The frontend maps these to tone and must not re-derive them.
VIX_ELEVATED_PCTILE = 0.60


def verdict_vix(
    vix_pctile: float | None, vix_status: str | None = None, settings: Settings | None = None
) -> str | None:
    """Which band the VIX percentile sits in: extreme / elevated / normal.

    None when there is no reading, which is distinct from "normal" -- an absent feed
    must not be coloured as though it had been measured and found unremarkable.
    """
    if vix_pctile is None or vix_status == "unavailable":
        return None
    s = settings or get_settings()
    if vix_pctile >= s.vix_extreme_pctile:
        return "extreme"
    if vix_pctile >= VIX_ELEVATED_PCTILE:
        return "elevated"
    return "normal"


def vix_bands(settings: Settings | None = None) -> dict[str, float]:
    """The thresholds the verdict uses, published so the UI can label them.

    Returned rather than hardcoded in the frontend for the same reason the verdict is:
    one of these is s.vix_extreme_pctile, which is configurable, and a legend that
    drifts from the rule is worse than no legend.
    """
    s = settings or get_settings()
    return {"elevated": VIX_ELEVATED_PCTILE, "extreme": s.vix_extreme_pctile}


def inputs_disagree(trend: str | None, breadth: str | None) -> bool:
    """True when the two legs return different verdicts.

    Surfaced as `mixed` so a neutral-from-disagreement is distinguishable from a
    neutral-from-both-middling. Without it, a halved book looks arbitrary: "neutral"
    alone does not say whether the market is quietly mid-range or whether trend and
    breadth are actively contradicting each other.
    """
    if trend is None or breadth is None:
        return False
    return trend != breadth


@dataclass(frozen=True)
class Regime:
    state: str                      # risk_on | neutral | risk_off
    risk_multiplier: float
    benchmark: str
    index_close: float | None
    index_sma200: float | None
    index_vs_200dma: float | None   # fraction, e.g. 0.043 = 4.3% above
    index_rising: bool | None
    breadth_pct: float | None
    vix: float | None
    vix_pctile: float | None
    vix_status: str
    as_of: dt.date
    reason: str
    # --- policy transparency (additive; none of these affect risk_multiplier) ---
    policy: str = "min"
    trend_verdict: str | None = None
    breadth_verdict: str | None = None
    mixed: bool = False
    benchmark_is_proxy: bool = True
    benchmark_caveat: str | None = None

    def to_api(self) -> dict:
        return {
            "state": self.state,
            "risk_multiplier": self.risk_multiplier,
            "benchmark": self.benchmark,
            "index_vs_200dma": self.index_vs_200dma,
            "index_rising": self.index_rising,
            "index_close": self.index_close,
            "index_sma200": self.index_sma200,
            "breadth_pct": self.breadth_pct,
            "vix": self.vix,
            "vix_pctile": self.vix_pctile,
            "vix_status": self.vix_status,
            "as_of": self.as_of.isoformat(),
            "reason": self.reason,
            # --- how the call was reached, so a halved book is legible ---
            "policy": self.policy,
            "policy_options": list(POLICIES),
            "trend_verdict": self.trend_verdict,
            "breadth_verdict": self.breadth_verdict,
            "mixed": self.mixed,
            # --- what the benchmark actually is ---
            "benchmark_is_proxy": self.benchmark_is_proxy,
            "benchmark_caveat": self.benchmark_caveat,
        }


def _vix_level(
    trade_date: dt.date, s: Settings
) -> tuple[float | None, float | None, str]:
    """India VIX close and its trailing percentile, as of `trade_date`.

    Returns (level, percentile, status). Status is one of:
        "available"    both level and percentile computed
        "no_history"   level found but too few prior sessions to rank it
        "missing"      configured, but no row for this date
        "unavailable"  not configured at all

    THE PERCENTILE IS BACKWARD-LOOKING, STRICTLY
    --------------------------------------------
    The window is the `vix_pctile_window` sessions ENDING at trade_date, and it is
    ranked with `<=` against that window only. Using the full series would let a
    2026 scan be ranked against 2020's COVID spike -- information that did not exist
    on the day -- and would quietly make every historical regime call optimistic.

    A LOW VIX IS NOT A CALM MARKET
    ------------------------------
    Only the HIGH tail feeds the regime rule (vix_extreme gates risk_on off and can
    force risk_off). A depressed VIX is deliberately NOT read as a reason to size up:
    complacency precedes several of the worst drawdowns on record, and this app has
    no evidence either way. The percentile is reported in full so a low reading is
    visible without being acted on.
    """
    if not s.vix_table or not s.vix_symbol:
        return None, None, "unavailable"

    from app.db import fetch_all

    # Table/column identifiers come from config, never from a request, and the key is
    # bound as a parameter.
    rows = fetch_all(
        f"""
        SELECT trade_date, close
          FROM {s.vix_table}
         WHERE index_key = %(key)s
           AND close IS NOT NULL
           AND trade_date <= %(d)s
         ORDER BY trade_date DESC
         LIMIT %(n)s
        """,
        {"key": s.vix_symbol, "d": trade_date, "n": s.vix_pctile_window},
        settings=s,
    )
    if not rows:
        log.warning("vix_missing", table=s.vix_table, key=s.vix_symbol, date=str(trade_date))
        return None, None, "missing"

    # rows[0] is the most recent session at or before trade_date.
    level = float(rows[0]["close"])
    window = [float(r["close"]) for r in rows]

    # Need a meaningful window before claiming a percentile. 30 sessions is the floor
    # at which "85th percentile" stops being a statement about four observations.
    if len(window) < 30:
        return level, None, "no_history"

    at_or_below = sum(1 for v in window if v <= level)
    pctile = at_or_below / len(window)
    return level, pctile, "available"


def compute_breadth(
    frames: dict[str, pl.DataFrame], settings: Settings | None = None
) -> tuple[float | None, int, int]:
    """Percent of the gated set closing above its own SMA200.

    Names without a valid SMA200 are excluded from BOTH numerator and denominator --
    counting them as "below" would drag breadth down every time a batch of recent
    listings entered the universe, which is a data artefact, not market weakness.
    """
    above = 0
    measured = 0
    for f in frames.values():
        close = f["close"].to_list()[-1]
        sma200 = f["sma200"].to_list()[-1]
        if close is None or sma200 is None:
            continue
        measured += 1
        if close > sma200:
            above += 1
    if measured == 0:
        return None, 0, 0
    return 100.0 * above / measured, above, measured


def evaluate(
    trade_date: dt.date,
    benchmark_bars: pl.DataFrame,
    frames: dict[str, pl.DataFrame],
    settings: Settings | None = None,
) -> Regime:
    s = settings or get_settings()

    index_close = index_sma200 = index_vs = None
    index_rising: bool | None = None

    if benchmark_bars.height > 0:
        close = benchmark_bars["close"]
        sma200_series = ind.sma(close, s.ma_slow)
        index_close = close.to_list()[-1]
        index_sma200 = sma200_series.to_list()[-1]
        then = (
            sma200_series.to_list()[-1 - s.slope_lookback]
            if benchmark_bars.height > s.slope_lookback
            else None
        )
        if index_sma200 is not None and index_sma200 > 0 and index_close is not None:
            index_vs = index_close / index_sma200 - 1.0
        if index_sma200 is not None and then is not None:
            index_rising = index_sma200 > then

    breadth_pct, _above, _measured = compute_breadth(frames, s)
    vix, vix_pctile, vix_status = _vix_level(trade_date, s)
    vix_extreme = vix_pctile is not None and vix_pctile >= s.vix_extreme_pctile

    trend_verdict = verdict_trend(index_vs, index_rising)
    breadth_verdict = verdict_breadth(breadth_pct)
    mixed = inputs_disagree(trend_verdict, breadth_verdict)

    state, reason = _map_state(
        index_vs, index_rising, breadth_pct, vix_extreme, vix_status, s.regime_policy
    )

    return Regime(
        state=state,
        risk_multiplier=RISK_MULTIPLIER[state],
        benchmark=s.benchmark,
        index_close=index_close,
        index_sma200=index_sma200,
        index_vs_200dma=index_vs,
        index_rising=index_rising,
        breadth_pct=breadth_pct,
        vix=vix,
        vix_pctile=vix_pctile,
        vix_status=vix_status,
        as_of=trade_date,
        reason=reason,
        policy=s.regime_policy,
        trend_verdict=trend_verdict,
        breadth_verdict=breadth_verdict,
        mixed=mixed,
        benchmark_is_proxy=s.benchmark_is_proxy,
        benchmark_caveat=benchmark_caveat(s),
    )


def _policy_min(
    index_vs: float | None,
    index_rising: bool | None,
    breadth_pct: float | None,
    vix_extreme: bool,
    vix_status: str,
) -> tuple[str, str]:
    """DEFAULT. The rule this app shipped with, byte-for-byte -- body untouched.

    MIN-WITH-CONFIRMATION, NOT AN ELEMENTWISE MIN
    ---------------------------------------------
    Read as a truth table over (trend, breadth) this is exactly unanimity:

        risk_on  <=> trend is risk_on  AND breadth is risk_on
        risk_off <=> trend is risk_off AND breadth is risk_off
        neutral  <=> otherwise

    So an extreme state requires the two legs to AGREE, and any disagreement degrades
    to neutral. That is "min" in the sense that the stronger leg can never carry the
    call on its own -- but it is NOT min(trend, breadth) elementwise. On the data this
    app was built against (index -2.17% below a falling 200DMA, breadth 60.6%) the
    two differ materially: unanimity returns neutral (x0.5) whereas an elementwise
    min returns risk_off (x0.0) and sizes every candidate to zero.

    Elementwise min is available as the "veto" policy. It is a different policy, not a
    stricter reading of this one, and switching to it changes position sizes.

    Unknown inputs collapse to NEUTRAL, never to risk_on. A missing benchmark must
    not read as permission to size up at full risk.
    """
    if index_vs is None or breadth_pct is None:
        return "neutral", "benchmark or breadth unavailable; defaulting to neutral"

    above_rising = index_vs > 0 and index_rising is True
    below = index_vs <= 0

    if above_rising and breadth_pct > 50.0 and not vix_extreme:
        return (
            "risk_on",
            f"index {index_vs * 100:+.1f}% above a rising 200DMA, breadth "
            f"{breadth_pct:.0f}%"
            + ("" if vix_status == "available" else " (VIX unavailable)"),
        )
    if below and (breadth_pct < 40.0 or vix_extreme):
        return (
            "risk_off",
            f"index {index_vs * 100:+.1f}% vs 200DMA with breadth {breadth_pct:.0f}%"
            + (" and VIX extreme" if vix_extreme else ""),
        )
    bits = []
    if index_vs > 0 and index_rising is not True:
        bits.append("200DMA not rising")
    if index_vs > 0 and breadth_pct <= 50.0:
        bits.append(f"breadth only {breadth_pct:.0f}%")
    if below:
        bits.append(f"index below 200DMA but breadth {breadth_pct:.0f}%")
    return "neutral", "; ".join(bits) or "mixed signals"


def _policy_blend(
    index_vs: float | None,
    index_rising: bool | None,
    breadth_pct: float | None,
    vix_extreme: bool,
    vix_status: str,
) -> tuple[str, str]:
    """ALTERNATIVE, off by default. Average the legs; a strong one offsets a weak one.

    ASSUMPTION: trend and breadth are SUBSTITUTABLE measures of the same underlying
    thing, so their average is meaningful. That is a real assumption and it may be
    wrong -- breadth can stay broad while an index tops, which is precisely the
    disagreement this policy averages away.

    Each leg scores risk_off=0.0, neutral=0.5, risk_on=1.0. The mean is banded at
    0.75 / 0.25. Those cut-offs are the even split of a three-level scale and are
    UNVALIDATED round numbers -- they have not been fitted to anything, and they were
    deliberately not tuned to make this policy agree or disagree with the default.
    """
    if index_vs is None or breadth_pct is None:
        return "neutral", "benchmark or breadth unavailable; defaulting to neutral"

    trend = verdict_trend(index_vs, index_rising)
    breadth = verdict_breadth(breadth_pct)
    score = (_SCORE[trend] + _SCORE[breadth]) / 2.0

    if vix_extreme:
        return (
            "risk_off",
            f"blend: VIX extreme overrides a blended score of {score:.2f}",
        )
    if score >= 0.75:
        state = "risk_on"
    elif score <= 0.25:
        state = "risk_off"
    else:
        state = "neutral"

    return (
        state,
        f"blend: trend {trend} + breadth {breadth} -> score {score:.2f} "
        f"(bands 0.25/0.75, unvalidated)"
        + ("" if vix_status == "available" else " (VIX unavailable)"),
    )


def _policy_veto(
    index_vs: float | None,
    index_rising: bool | None,
    breadth_pct: float | None,
    vix_extreme: bool,
    vix_status: str,
) -> tuple[str, str]:
    """ALTERNATIVE, off by default. Elementwise min -- any risk_off leg forces risk_off.

    ASSUMPTION: each leg can INDEPENDENTLY disqualify the market, so the weakest leg
    decides and agreement is not required. This is the literal "weakest input wins"
    reading.

    Strictly more conservative than the default, and being more conservative is not
    the same as being more correct: this policy stands the book down on a single weak
    leg, which on a broad-but-choppy tape means sitting out a market where most stocks
    are above their 200DMA. On the data this app was built against it returns risk_off
    and sizes every candidate to zero, where the default returns neutral.
    """
    if index_vs is None or breadth_pct is None:
        return "neutral", "benchmark or breadth unavailable; defaulting to neutral"

    trend = verdict_trend(index_vs, index_rising)
    breadth = verdict_breadth(breadth_pct)
    legs = [trend, breadth] + (["risk_off"] if vix_extreme else [])
    state = min(legs, key=lambda v: _ORDER[v])

    return (
        state,
        f"veto: weakest leg wins -- trend {trend}, breadth {breadth}"
        + (", VIX extreme" if vix_extreme else "")
        + ("" if vix_status == "available" else " (VIX unavailable)"),
    )


_POLICY_FNS = {"min": _policy_min, "blend": _policy_blend, "veto": _policy_veto}


def _map_state(
    index_vs: float | None,
    index_rising: bool | None,
    breadth_pct: float | None,
    vix_extreme: bool,
    vix_status: str,
    policy: str = "min",
) -> tuple[str, str]:
    """Dispatch to the configured combination policy.

    An unknown policy name raises rather than falling back to the default: silently
    running "min" when the operator asked for "veto" would misreport why the book is
    sized the way it is.
    """
    fn = _POLICY_FNS.get(policy)
    if fn is None:
        raise ValueError(
            f"unknown regime_policy {policy!r}; expected one of {POLICIES}"
        )
    return fn(index_vs, index_rising, breadth_pct, vix_extreme, vix_status)

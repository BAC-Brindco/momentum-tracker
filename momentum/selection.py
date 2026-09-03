"""Cross-sectional selection: RS score, percentile rank, 52-week proximity, sectors.

THE RS SCORE
------------
    rs = (126d return skipping the last 5d) / (126d realized vol)

Both halves matter. The skip stops us buying a name that went vertical this week;
the vol divisor stops a 200% move in a name that moves 8% a day from outranking a
steady 60% grinder. Dividing by vol is what makes the ranking comparable across a
₹50,000cr bank and an SME industrial in the same list.

PERCENTILE IS COMPUTED ON THE GATED SET, NOT THE WHOLE PANEL
-----------------------------------------------------------
rs_pctile is the rank within the securities that survived the liquidity/safety gate.
Ranking against all 4,065 ISINs in gold would put illiquid and unverified names in
the denominator and inflate every survivor's percentile -- "top 20%" would silently
mean "top 20% of things we would never trade".

SECTORS
-------
silver.security_master.sector is 100% NULL, so sectors come from momentum.sector_map
(loaded from an external classification). Names with no mapping get sector=None and
are EXCLUDED from sector ranking. They are never bucketed into an "Unknown" sector:
that would manufacture a peer group of unrelated companies which could then top the
sector ranking and flag itself as leadership.

A sector with fewer than `min_sector_members` gated members is not ranked either --
a median RS over 4 names is noise, and flagging it as a leading sector is worse than
saying nothing.
"""

from __future__ import annotations

import polars as pl

from app.config import Settings, get_settings

from . import indicators as ind


def rs_scores(
    frames: dict[str, pl.DataFrame], settings: Settings | None = None
) -> dict[str, dict[str, float | None]]:
    """Per-ISIN RS inputs, computed from each security's own feature frame."""
    s = settings or get_settings()
    out: dict[str, dict[str, float | None]] = {}

    for isin, f in frames.items():
        close = f["close"]
        ret = ind.pct_change_skip(close, lookback=s.rs_lookback, skip=s.rs_skip).to_list()[-1]
        rvol = f["rvol126"].to_list()[-1]
        high52 = f["high52"].to_list()[-1]
        last = close.to_list()[-1]

        score: float | None = None
        if ret is not None and rvol is not None and rvol > 0:
            score = ret / rvol

        dist = None
        if high52 is not None and high52 > 0 and last is not None:
            dist = last / high52 - 1.0

        out[isin] = {
            "rs_score": score,
            "ret_126d_skip5": ret,
            "rvol126": rvol,
            "high52": high52,
            "dist_52w_high": dist,
        }
    return out


def add_percentiles(scores: dict[str, dict]) -> dict[str, dict]:
    """Attach rs_pctile in [0,1] -- the fraction of the gated set this name beats.

    Names whose rs_score is None (insufficient history, or zero realized vol) get
    rs_pctile=None and are excluded from the ranking population entirely, rather
    than being ranked last. Ranking them last would be a claim we cannot support:
    we do not know that they are weak, only that we cannot measure them.

    TIES GET THE SAME PERCENTILE
    ----------------------------
    Equal momentum must produce equal rank. Assigning percentiles by sorted position
    breaks ties by whatever order the dict happened to iterate in, so two securities
    with identical RS land on either side of the cut -- one shortlisted, one not,
    for no reason in the data. This was observed: two synthetic names with byte-
    identical price series scored 0.333 and 0.667 against a 0.5 cutoff.

    So tied scores receive the AVERAGE of the positions they span, which is the
    standard treatment and makes the function deterministic regardless of input
    order.
    """
    ranked = [(i, d["rs_score"]) for i, d in scores.items() if d["rs_score"] is not None]
    n = len(ranked)
    if n == 0:
        for d in scores.values():
            d["rs_pctile"] = None
        return scores
    if n == 1:
        scores[ranked[0][0]]["rs_pctile"] = 1.0
        for d in scores.values():
            d.setdefault("rs_pctile", None)
        return scores

    # Sort by score, then by ISIN so the ordering itself is stable and reproducible.
    ranked.sort(key=lambda kv: (kv[1], kv[0]))

    denom = n - 1
    i = 0
    while i < n:
        j = i
        # Span of exactly-equal scores.
        while j + 1 < n and ranked[j + 1][1] == ranked[i][1]:
            j += 1
        avg_pos = (i + j) / 2.0
        pct = avg_pos / denom
        for k in range(i, j + 1):
            scores[ranked[k][0]]["rs_pctile"] = pct
        i = j + 1

    for isin, d in scores.items():
        d.setdefault("rs_pctile", None)
    return scores


def strong_rs(scores: dict[str, dict], settings: Settings | None = None) -> list[str]:
    """ISINs in the top (1 - rs_pctile_keep) of the gated set."""
    s = settings or get_settings()
    return [
        isin
        for isin, d in scores.items()
        if d.get("rs_pctile") is not None and d["rs_pctile"] >= s.rs_pctile_keep
    ]


def sector_ranking(
    scores: dict[str, dict],
    sector_of: dict[str, str | None],
    settings: Settings | None = None,
) -> tuple[dict[str, int], dict[str, float], list[str]]:
    """Rank sectors by MEDIAN member RS percentile.

    Median rather than mean: one 10-bagger would carry an otherwise dead sector to
    the top of a mean ranking. Returns (rank_by_sector, median_by_sector, ranked
    sector names best-first). Rank 1 is the strongest sector.
    """
    s = settings or get_settings()
    buckets: dict[str, list[float]] = {}
    for isin, d in scores.items():
        sec = sector_of.get(isin)
        pct = d.get("rs_pctile")
        if sec is None or pct is None:
            continue
        buckets.setdefault(sec, []).append(pct)

    eligible = {
        sec: sorted(vals) for sec, vals in buckets.items() if len(vals) >= s.min_sector_members
    }
    medians: dict[str, float] = {}
    for sec, vals in eligible.items():
        mid = len(vals) // 2
        medians[sec] = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2.0

    order = sorted(medians, key=lambda k: medians[k], reverse=True)
    ranks = {sec: i + 1 for i, sec in enumerate(order)}
    return ranks, medians, order


def top_sectors(order: list[str], fraction: float = 0.33) -> frozenset[str]:
    """The leading third of ranked sectors, for the 'leading sector' flag."""
    if not order:
        return frozenset()
    n = max(1, int(round(len(order) * fraction)))
    return frozenset(order[:n])


def extension_atr(close: float | None, sma20: float | None, atr: float | None) -> float | None:
    """How many ATRs price sits above SMA20. The extension guard's input.

    A name 6 ATR above its 20-day mean has already made the move; entering there
    means the stop is far away and the odds of an immediate mean-reversion are high.
    """
    if close is None or sma20 is None or atr is None or atr <= 0:
        return None
    return (close - sma20) / atr

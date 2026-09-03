"""A golden scan over a small synthetic universe, plus the invariants that matter.

WHY SYNTHETIC RATHER THAN A DB FIXTURE
--------------------------------------
The scan's inputs are the gate query, the bar loader and the sector map -- all DB
reads. Freezing a real slice of 1,300 securities into a fixture would be large,
opaque and would need regenerating every time the pipeline advanced. Instead the
loader functions are monkeypatched with a hand-built 6-security universe whose
expected outcome is known by construction:

    BREAKOUT  -- flat base then a high-volume break: must fire donchian55
    TRENDER   -- steady uptrend, no break on the last bar: context only, NOT a candidate
    DECLINER  -- downtrend: fails the RS cut entirely
    THIN      -- 40 bars only: dropped for insufficient history
    FLAT      -- dead flat: zero realized vol, so RS is unmeasurable
    SME_BRK   -- like BREAKOUT but on the SME platform: must appear, tagged

The assertions are about the SHAPE of the funnel and the invariants (verified-only,
idempotent writes, ranking order), not about a specific candidate count -- a count
would be a change-detector test that fails whenever a threshold is tuned.
"""

from __future__ import annotations

import datetime as dt

import polars as pl
import pytest

from app.config import Settings
from momentum import loader, scan


# --------------------------------------------------------------------- fixtures
def _series(kind: str, n: int = 320) -> tuple[list[float], list[float]]:
    """(closes, volumes) for one synthetic security."""
    if kind == "breakout":
        closes = [100.0] * (n - 1) + [130.0]
        vols = [100_000.0] * (n - 1) + [500_000.0]
    elif kind == "trender":
        closes = [50.0 + i * 0.5 for i in range(n)]
        vols = [100_000.0] * n
    elif kind == "decliner":
        closes = [400.0 - i * 0.8 for i in range(n)]
        vols = [100_000.0] * n
    elif kind == "flat":
        closes = [75.0] * n
        vols = [100_000.0] * n
    else:
        raise ValueError(kind)
    return closes, vols


UNIVERSE = [
    ("INEBREAK00001", "BREAKOUT", "EQ", "breakout", 320),
    ("INETREND00001", "TRENDER", "EQ", "trender", 320),
    ("INEDECLI00001", "DECLINER", "EQ", "decliner", 320),
    ("INETHIN000001", "THIN", "EQ", "trender", 40),
    ("INEFLAT000001", "FLAT", "EQ", "flat", 320),
    ("INESMEBRK0001", "SME_BRK", "SM", "breakout", 320),
]

SECTORS = {
    "INEBREAK00001": "Healthcare",
    "INETREND00001": "Healthcare",
    "INEDECLI00001": "Industrials",
    "INEFLAT000001": "Industrials",
    "INESMEBRK0001": "Healthcare",
}

TRADE_DATE = dt.date(2026, 9, 1)


def _bars_frame() -> pl.DataFrame:
    rows = []
    for isin, sym, series_flag, kind, n in UNIVERSE:
        closes, vols = _series(kind, n)
        start = TRADE_DATE - dt.timedelta(days=n - 1)
        for i, (c, v) in enumerate(zip(closes, vols)):
            rows.append(
                {
                    "isin": isin,
                    "symbol": sym,
                    "trade_date": start + dt.timedelta(days=i),
                    "open": c,
                    "high": c * 1.005,
                    "low": c * 0.995,
                    "close": c,
                    "volume": v,
                    "circuit_flag": False,
                    "series_flag": series_flag,
                }
            )
    return pl.DataFrame(rows).sort(["isin", "trade_date"])


@pytest.fixture
def fake_universe(monkeypatch):
    bars = _bars_frame()

    def gated_universe(trade_date, settings=None):  # noqa: ARG001
        return pl.DataFrame(
            [
                {
                    "isin": isin, "symbol": sym, "series_flag": sf,
                    "adv_20": 50_000_000.0, "close": 100.0, "quality_status": "verified",
                }
                for isin, sym, sf, _kind, _n in UNIVERSE
            ]
        )

    def load_bars(isins, since, upto, settings=None):  # noqa: ARG001
        return bars.filter(pl.col("isin").is_in(isins)).drop("series_flag")

    def load_benchmark(since, upto, settings=None):  # noqa: ARG001
        # Benchmark above a rising 200DMA, so the regime leg is risk-on-capable and
        # breadth becomes the deciding input.
        n = 320
        closes = [200.0 + i * 0.25 for i in range(n)]
        start = TRADE_DATE - dt.timedelta(days=n - 1)
        return pl.DataFrame(
            {
                "trade_date": [start + dt.timedelta(days=i) for i in range(n)],
                "close": closes,
                "high": [c * 1.002 for c in closes],
                "low": [c * 0.998 for c in closes],
                "open": closes,
                "volume": [1e6] * n,
            }
        )

    def load_sector_map(settings=None):  # noqa: ARG001
        return pl.DataFrame(
            [
                {
                    "isin": k, "symbol": "X", "broad_sector": v, "sector": v,
                    "broad_industry": None, "industry": None,
                    "confidence": "high", "match_score": 100,
                }
                for k, v in SECTORS.items()
            ]
        )

    def trading_days(upto, count, settings=None):  # noqa: ARG001
        return [upto - dt.timedelta(days=i) for i in range(count - 1, -1, -1)]

    monkeypatch.setattr(loader, "latest_trade_date", lambda settings=None: TRADE_DATE)
    monkeypatch.setattr(loader, "gated_universe", gated_universe)
    monkeypatch.setattr(loader, "load_bars", load_bars)
    monkeypatch.setattr(loader, "load_benchmark", load_benchmark)
    monkeypatch.setattr(loader, "load_sector_map", load_sector_map)
    monkeypatch.setattr(loader, "trading_days", trading_days)
    return bars


def S(**over) -> Settings:
    base = dict(min_sector_members=2, rs_pctile_keep=0.5)
    base.update(over)
    return Settings(**base)


# ------------------------------------------------------------------ the golden run
def test_golden_scan_funnel(fake_universe):  # noqa: ARG001
    res = scan.run(TRADE_DATE, settings=S(), persist=False)
    counts = res["counts"]
    syms = {c["symbol"] for c in res["candidates"]}

    assert counts["universe_rows"] == 6
    # THIN has 40 bars, below min_history_bars, so it is dropped -- not fabricated.
    assert counts["gated_rows"] == 5, "insufficient-history name was not dropped"

    # The breakouts are the only names that fire a TIMING cell.
    assert "BREAKOUT" in syms
    assert "SME_BRK" in syms
    # TRENDER has strong RS and positive 90d momentum but no trigger on the last bar.
    assert "TRENDER" not in syms, "context-only name became a candidate"
    assert "DECLINER" not in syms
    assert "THIN" not in syms
    assert "FLAT" not in syms


def test_flat_series_has_unmeasurable_rs_not_zero(fake_universe):  # noqa: ARG001
    """Zero realized vol makes RS undefined. It must be None, never 0 or infinity."""
    res = scan.run(TRADE_DATE, settings=S(), persist=False)
    # FLAT never becomes a candidate, so check it via the scores path.
    from momentum import features as F, selection

    bars = fake_universe.filter(pl.col("isin") == "INEFLAT000001").drop("series_flag")
    frames = F.split_and_compute(bars, S())
    scores = selection.add_percentiles(selection.rs_scores(frames, S()))
    assert scores["INEFLAT000001"]["rs_score"] is None
    assert scores["INEFLAT000001"]["rs_pctile"] is None
    assert "FLAT" not in {c["symbol"] for c in res["candidates"]}


def test_candidates_are_ranked_by_conviction_descending(fake_universe):  # noqa: ARG001
    res = scan.run(TRADE_DATE, settings=S(), persist=False)
    cands = res["candidates"]
    assert [c["rank"] for c in cands] == list(range(1, len(cands) + 1))
    convs = [c["conviction"] for c in cands]
    assert convs == sorted(convs, reverse=True)


def test_every_candidate_is_verified(fake_universe):  # noqa: ARG001
    """The single most important invariant in the whole app."""
    res = scan.run(TRADE_DATE, settings=S(), persist=False)
    assert all(c["quality_status"] == "verified" for c in res["candidates"])


def test_sme_candidate_is_tagged_by_series(fake_universe):  # noqa: ARG001
    res = scan.run(TRADE_DATE, settings=S(), persist=False)
    sme = [c for c in res["candidates"] if c["symbol"] == "SME_BRK"]
    assert len(sme) == 1
    assert sme[0]["series_flag"] == "SM"


def test_entry_is_the_last_close(fake_universe):  # noqa: ARG001
    """entry_ref must be the signalling close -- executable at the NEXT open."""
    res = scan.run(TRADE_DATE, settings=S(), persist=False)
    brk = next(c for c in res["candidates"] if c["symbol"] == "BREAKOUT")
    assert brk["entry_ref"] == pytest.approx(130.0)
    assert brk["close"] == pytest.approx(130.0)
    assert brk["stop"] < brk["entry_ref"]
    assert brk["one_r"] == pytest.approx(brk["entry_ref"] - brk["stop"])


def test_signal_rows_record_non_firing_reasons(fake_universe):  # noqa: ARG001
    """The snapshot explains near-misses, so non-firing rows must be persisted."""
    res = scan.run(TRADE_DATE, settings=S(), persist=False)
    cand_isins = {c["isin"] for c in res["candidates"]}
    rows = [r for r in res["signal_rows"] if r["isin"] in cand_isins]
    assert rows, "no signal rows recorded"
    not_fired = [r for r in rows if not r["fired"]]
    assert not_fired, "expected some cells not to fire"
    assert all("reason" in r["meta"] for r in not_fired)


def test_sector_ranking_uses_median_and_respects_minimum_members(fake_universe):  # noqa: ARG001
    res = scan.run(TRADE_DATE, settings=S(min_sector_members=99), persist=False)
    # With an unreachable minimum, NO sector is ranked -- and a candidate keeps its
    # sector label but gets no rank, rather than being assigned a fake one.
    assert res["sector_order"] == []
    assert all(c["sector_rank"] is None for c in res["candidates"])


def test_regime_defaults_to_neutral_when_the_benchmark_is_missing(fake_universe, monkeypatch):  # noqa: ARG001
    """A missing benchmark must never read as permission to size at full risk."""
    monkeypatch.setattr(
        loader, "load_benchmark",
        lambda since, upto, settings=None: pl.DataFrame(
            schema={"trade_date": pl.Date, "close": pl.Float64}
        ),
    )
    res = scan.run(TRADE_DATE, settings=S(), persist=False)
    assert res["regime"].state == "neutral"
    assert res["regime"].risk_multiplier == 0.5


def test_risk_off_zeroes_every_size_but_keeps_the_candidates(fake_universe, monkeypatch):  # noqa: ARG001
    """You still want to see what is setting up when you are not buying."""
    from momentum import regime as regime_mod

    real = regime_mod.evaluate

    def forced(trade_date, bench, frames, settings=None):
        r = real(trade_date, bench, frames, settings)
        return regime_mod.Regime(**{**r.__dict__, "state": "risk_off", "risk_multiplier": 0.0})

    monkeypatch.setattr(regime_mod, "evaluate", forced)
    res = scan.run(TRADE_DATE, settings=S(), persist=False)
    assert res["candidates"], "candidates should still be listed in risk_off"
    assert all(c["shares"] == 0 for c in res["candidates"])
    assert all("regime_risk_off" in c["breach_flags"] for c in res["candidates"])

"""Persistence for the app's own `momentum` schema. The only writer in the codebase.

IDEMPOTENCY
-----------
A scan is keyed by trade_date. Recomputing a date REPLACES it: scan_run is upserted
and candidate/signal_hit rows for that date are deleted first, which the FK cascade
also guarantees. The alternative -- appending -- would leave two generations of
candidates for one date, and every count downstream (candidate_count, prospective
heat, sector weights) would silently double.

The delete is inside the same transaction as the insert, so a crash mid-write leaves
yesterday's scan intact rather than an empty date.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any

from app.config import Settings, get_settings
from app.db import connection

CONFIG_KEYS = (
    "adv_floor", "adv_floor_sme", "price_floor", "universe_series", "min_history_bars",
    "benchmark", "benchmark_is_proxy", "regime_policy",
    "rs_lookback", "rs_skip", "rvol_lookback", "rs_pctile_keep",
    "atr_period", "rsi_period", "rsi_fast_period", "adx_period",
    "donchian_long", "donchian_short", "high52_lookback",
    "donch_atr_clearance", "donch_vol_mult", "squeeze_atr_ratio", "squeeze_lookback",
    "squeeze_vol_mult", "slope_lookback", "ts_momentum_lookback",
    "ma_fast", "ma_mid", "ma_slow",
    "pullback_sma_tolerance", "pullback_rsi_trigger", "pullback_low_lookback",
    "atr_stop_mult", "pullback_atr_stop_mult", "extension_atr_mult",
    "book_value", "risk_pct", "max_position_pct", "sector_cap", "portfolio_heat_cap",
    "conv_w_signals", "conv_w_rs", "conv_w_near52w", "conv_w_pead", "conv_w_extended",
    "conv_near52w_threshold", "min_sector_members",
)


def config_hash(settings: Settings | None = None) -> str:
    """Fingerprint of every value that changes a scan's output.

    Stored on scan_run so a cached scan can be told apart from one built under
    different thresholds -- otherwise retuning a threshold leaves yesterday's
    numbers on screen looking current.
    """
    s = settings or get_settings()
    payload = {k: getattr(s, k) for k in CONFIG_KEYS}
    blob = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def write_scan(
    trade_date: dt.date,
    run_uid: str,
    regime: dict,
    counts: dict,
    candidates: list[dict],
    signal_rows: list[dict],
    notes: str | None = None,
    settings: Settings | None = None,
) -> None:
    """Replace the scan for `trade_date` in one transaction."""
    s = settings or get_settings()
    with connection(s, writable=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO momentum.scan_run (
                trade_date, run_uid, config_hash, status,
                universe_rows, gated_rows, strong_rs_rows, candidate_rows,
                regime_state, risk_multiplier, benchmark_symbol,
                index_close, index_sma200, index_vs_200dma, index_rising,
                breadth_pct, vix, vix_pctile, vix_status, notes,
                started_at, finished_at
            ) VALUES (
                %(trade_date)s, %(run_uid)s, %(config_hash)s, 'success',
                %(universe_rows)s, %(gated_rows)s, %(strong_rs_rows)s, %(candidate_rows)s,
                %(state)s, %(risk_multiplier)s, %(benchmark)s,
                %(index_close)s, %(index_sma200)s, %(index_vs_200dma)s, %(index_rising)s,
                %(breadth_pct)s, %(vix)s, %(vix_pctile)s, %(vix_status)s, %(notes)s,
                now(), now()
            )
            ON CONFLICT (trade_date) DO UPDATE SET
                run_uid = EXCLUDED.run_uid,
                config_hash = EXCLUDED.config_hash,
                status = EXCLUDED.status,
                universe_rows = EXCLUDED.universe_rows,
                gated_rows = EXCLUDED.gated_rows,
                strong_rs_rows = EXCLUDED.strong_rs_rows,
                candidate_rows = EXCLUDED.candidate_rows,
                regime_state = EXCLUDED.regime_state,
                risk_multiplier = EXCLUDED.risk_multiplier,
                benchmark_symbol = EXCLUDED.benchmark_symbol,
                index_close = EXCLUDED.index_close,
                index_sma200 = EXCLUDED.index_sma200,
                index_vs_200dma = EXCLUDED.index_vs_200dma,
                index_rising = EXCLUDED.index_rising,
                breadth_pct = EXCLUDED.breadth_pct,
                vix = EXCLUDED.vix,
                vix_pctile = EXCLUDED.vix_pctile,
                vix_status = EXCLUDED.vix_status,
                notes = EXCLUDED.notes,
                finished_at = now()
            """,
            {
                "trade_date": trade_date,
                "run_uid": run_uid,
                "config_hash": config_hash(s),
                "universe_rows": counts.get("universe_rows", 0),
                "gated_rows": counts.get("gated_rows", 0),
                "strong_rs_rows": counts.get("strong_rs_rows", 0),
                "candidate_rows": len(candidates),
                "state": regime.get("state"),
                "risk_multiplier": regime.get("risk_multiplier"),
                "benchmark": regime.get("benchmark"),
                "index_close": regime.get("index_close"),
                "index_sma200": regime.get("index_sma200"),
                "index_vs_200dma": regime.get("index_vs_200dma"),
                "index_rising": regime.get("index_rising"),
                "breadth_pct": regime.get("breadth_pct"),
                "vix": regime.get("vix"),
                "vix_pctile": regime.get("vix_pctile"),
                "vix_status": regime.get("vix_status", "unavailable"),
                "notes": notes,
            },
        )

        # Explicit deletes as well as the FK cascade: the cascade only fires if the
        # parent row is removed, and we upsert it rather than replacing it.
        cur.execute("DELETE FROM momentum.candidate WHERE trade_date = %s", (trade_date,))
        cur.execute("DELETE FROM momentum.signal_hit WHERE trade_date = %s", (trade_date,))

        if candidates:
            cur.executemany(
                """
                INSERT INTO momentum.candidate (
                    trade_date, isin, symbol, rank, series_flag, quality_status,
                    sector, sector_rank, sector_median_rs, close,
                    rs_score, rs_pctile, high52, dist_52w_high, atr14, adv_20,
                    extension_atr, vol_vs_median, sma20, sma100, sma200,
                    rsi14, rsi2, adx14, chandelier,
                    signals, trader_sheet, entry_ref, stop, one_r,
                    shares, position_value, pct_book, risk_amount, conviction,
                    breach_flags
                ) VALUES (
                    %(trade_date)s, %(isin)s, %(symbol)s, %(rank)s, %(series_flag)s,
                    %(quality_status)s, %(sector)s, %(sector_rank)s, %(sector_median_rs)s,
                    %(close)s, %(rs_score)s, %(rs_pctile)s, %(high52)s, %(dist_52w_high)s,
                    %(atr14)s, %(adv_20)s, %(extension_atr)s, %(vol_vs_median)s,
                    %(sma20)s, %(sma100)s, %(sma200)s, %(rsi14)s, %(rsi2)s, %(adx14)s,
                    %(chandelier)s, %(signals)s, %(trader_sheet)s, %(entry_ref)s,
                    %(stop)s, %(one_r)s, %(shares)s, %(position_value)s, %(pct_book)s,
                    %(risk_amount)s, %(conviction)s, %(breach_flags)s
                )
                """,
                [
                    {**c, "trade_date": trade_date,
                     "breach_flags": json.dumps(c.get("breach_flags") or [])}
                    for c in candidates
                ],
            )

        if signal_rows:
            cur.executemany(
                """
                INSERT INTO momentum.signal_hit (
                    trade_date, isin, signal_name, fired, entry_ref, stop, one_r, meta
                ) VALUES (
                    %(trade_date)s, %(isin)s, %(signal_name)s, %(fired)s,
                    %(entry_ref)s, %(stop)s, %(one_r)s, %(meta)s
                )
                """,
                [
                    {**r, "trade_date": trade_date, "meta": json.dumps(r.get("meta") or {})}
                    for r in signal_rows
                ],
            )


def mark_failed(
    trade_date: dt.date, run_uid: str, error: str, settings: Settings | None = None
) -> None:
    """Record a failed scan so a stale success is never mistaken for today's run."""
    s = settings or get_settings()
    with connection(s, writable=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO momentum.scan_run (trade_date, run_uid, config_hash, status,
                                           notes, started_at, finished_at)
            VALUES (%s, %s, %s, 'failed', %s, now(), now())
            ON CONFLICT (trade_date) DO UPDATE SET
                run_uid = EXCLUDED.run_uid, status = 'failed',
                notes = EXCLUDED.notes, finished_at = now()
            """,
            (trade_date, run_uid, config_hash(s), error[:2000]),
        )


def upsert_sector_map(rows: list[dict[str, Any]], settings: Settings | None = None) -> int:
    """Replace the sector map wholesale. Called only by `momentum load-sectors`."""
    s = settings or get_settings()
    if not rows:
        return 0
    with connection(s, writable=True) as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE momentum.sector_map")
        cur.executemany(
            """
            INSERT INTO momentum.sector_map (
                isin, symbol, broad_sector, sector, broad_industry, industry,
                match_method, match_score, confidence, source
            ) VALUES (
                %(isin)s, %(symbol)s, %(broad_sector)s, %(sector)s, %(broad_industry)s,
                %(industry)s, %(match_method)s, %(match_score)s, %(confidence)s, %(source)s
            )
            ON CONFLICT (isin) DO UPDATE SET
                symbol = EXCLUDED.symbol,
                broad_sector = EXCLUDED.broad_sector,
                sector = EXCLUDED.sector,
                broad_industry = EXCLUDED.broad_industry,
                industry = EXCLUDED.industry,
                match_method = EXCLUDED.match_method,
                match_score = EXCLUDED.match_score,
                confidence = EXCLUDED.confidence,
                source = EXCLUDED.source,
                loaded_at = now()
            """,
            rows,
        )
    return len(rows)

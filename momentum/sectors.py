"""Load an external sector classification and key it by ISIN.

WHY THIS FILE EXISTS
--------------------
silver.security_master.sector is 100% NULL (0 non-null of 7,083 rows), so the
pipeline cannot supply sectors. The source used here is an operator-supplied
classification workbook whose join key is the NSE SYMBOL.

WHY THE STORED KEY IS ISIN, NOT SYMBOL
--------------------------------------
Symbols change. The pipeline learned this the expensive way -- URAVI became URAVIDEF
and NSE filed its 2022 bonus under the new symbol. If this map were symbol-keyed,
every renamed company would silently lose its sector on the day it renamed, and
sector momentum would quietly shift as names dropped out. So resolution happens once
at load time, through silver.security_master.symbol_history, and the ISIN is stored.

MATCH SCORES ARE NOT IGNORED
----------------------------
The source workbook was itself produced by fuzzy matching and carries Match Method
and Match Score columns. Rows below `sector_min_match_score` are DROPPED, and rows
below `sector_low_confidence_below` are stored with confidence='low' so a weak match
stays visible rather than being laundered into a fact.

Only Exchange='NSE' rows are used: BSE tickers do not join to NSE symbols, and
letting them through would produce spurious matches on short shared tickers.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import structlog

from app.config import Settings, get_settings
from app.db import fetch_all

from . import store

log = structlog.get_logger(__name__)

# Positional, because the header text has varied (one column header is missing its
# closing parenthesis in the source file).
COL_EXCHANGE = 2
COL_TICKER = 3
COL_BROAD_SECTOR = 4
COL_SECTOR = 5
COL_BROAD_INDUSTRY = 6
COL_INDUSTRY = 7
COL_MATCH_METHOD = 8
COL_MATCH_SCORE = 9


def read_workbook(path: Path) -> list[dict[str, Any]]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    out: list[dict[str, Any]] = []
    for r in rows[1:]:
        if len(r) <= COL_MATCH_SCORE:
            continue
        if r[COL_EXCHANGE] != "NSE" or not r[COL_TICKER] or not r[COL_BROAD_SECTOR]:
            continue
        try:
            score = int(r[COL_MATCH_SCORE]) if r[COL_MATCH_SCORE] is not None else 0
        except (TypeError, ValueError):
            score = 0
        out.append(
            {
                "symbol": str(r[COL_TICKER]).strip().upper(),
                "broad_sector": r[COL_BROAD_SECTOR],
                "sector": r[COL_SECTOR],
                "broad_industry": r[COL_BROAD_INDUSTRY],
                "industry": r[COL_INDUSTRY],
                "match_method": r[COL_MATCH_METHOD],
                "match_score": score,
            }
        )
    return out


def _symbol_to_isin(settings: Settings | None = None) -> dict[str, str]:
    """Current symbols plus every historical symbol, mapped to ISIN.

    Current symbols are inserted LAST so they win any collision with a historical
    symbol belonging to a different company -- a ticker that was recycled must
    resolve to whoever holds it now.
    """
    rows = fetch_all(
        """
        SELECT isin, symbol, symbol_history
          FROM silver.security_master
         WHERE status <> 'delisted' OR status IS NULL
        """,
        settings=settings,
    )
    hist: dict[str, str] = {}
    current: dict[str, str] = {}
    for r in rows:
        isin = r["isin"]
        current[str(r["symbol"]).strip().upper()] = isin
        h = r["symbol_history"]
        if isinstance(h, list):
            for entry in h:
                sym = entry.get("symbol") if isinstance(entry, dict) else entry
                if sym:
                    hist[str(sym).strip().upper()] = isin
    return {**hist, **current}


def load(
    path: Path | None = None, settings: Settings | None = None
) -> dict[str, Any]:
    s = settings or get_settings()
    src = path or s.sector_source_xlsx
    if src is None:
        raise RuntimeError("no sector_source_xlsx configured")
    src = Path(src)
    if not src.exists():
        raise FileNotFoundError(f"sector source not found: {src}")

    raw = read_workbook(src)
    sym2isin = _symbol_to_isin(s)

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    dropped_low_score = 0
    unresolved: list[str] = []

    for r in raw:
        if r["match_score"] < s.sector_min_match_score:
            dropped_low_score += 1
            continue
        isin = sym2isin.get(r["symbol"])
        if isin is None:
            unresolved.append(r["symbol"])
            continue
        if isin in seen:
            # Two source rows resolving to one ISIN (a rename present under both
            # names). First wins -- the file is ordered by descending match quality.
            continue
        seen.add(isin)
        rows.append(
            {
                "isin": isin,
                "symbol": r["symbol"],
                "broad_sector": r["broad_sector"],
                "sector": r["sector"],
                "broad_industry": r["broad_industry"],
                "industry": r["industry"],
                "match_method": r["match_method"],
                "match_score": r["match_score"],
                "confidence": "low"
                if r["match_score"] < s.sector_low_confidence_below
                else "high",
                "source": src.name,
            }
        )

    written = store.upsert_sector_map(rows, s)
    stats = {
        "source": str(src),
        "nse_rows_in_file": len(raw),
        "written": written,
        "dropped_low_match_score": dropped_low_score,
        "unresolved_symbols": len(unresolved),
        "low_confidence": sum(1 for r in rows if r["confidence"] == "low"),
        "unresolved_sample": sorted(unresolved)[:15],
    }
    log.info("sector_map_loaded", **{k: v for k, v in stats.items() if k != "unresolved_sample"})
    return stats

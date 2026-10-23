"""Per-equity style factor exposures, after Bloomberg TLTS / PORT MAC3 Global Equity.

WHAT AN EXPOSURE IS
-------------------
A z-score (sigma) of one stock's descriptor against the estimation universe on one
date:  z = (x - cap-weighted mean) / equal-weighted std.  0 is the market-cap-
weighted average stock (so the "market" sits at 0 on every factor, as in TLTS) and -1
is one standard deviation below it. That asymmetric choice is MAC3's and Barra's: the
cap-weighted mean makes the index itself neutral, while the equal-weighted std keeps
a handful of mega caps from setting the scale for 2,800 names.

Raw descriptors are clipped at their 1st/99th percentiles before standardising, the
z-scores at +/-3 after, and then standardised once more so the clip does not leave
the mean off zero. A composite is the mean of whichever component z-scores exist for
that name, standardised again.

ESTIMATION UNIVERSE
-------------------
The scan's gated universe on the date (verified, ADV and price floors): the stocks
the tracker would trade. Cap weights come from Screener's market cap, rolled to the
session's close. A name without a market cap still gets exposures; it just carries
no weight in the mean.

THE FACTORS, AND WHERE THEY DEPART FROM MAC3
--------------------------------------------
Price factors (mkt.eod + the NIFTY 500 index, point-in-time):
  beta          WLS of daily returns on NIFTY 500, 252 sessions, 63-session half-life,
                with a one-day-lagged market term added in (Dimson). Indian small caps
                trade non-synchronously; the plain daily beta of an illiquid name is
                biased toward zero, and the lag term recovers most of that.
  resid_vol     annualised std of that regression's residuals
  volatility    composite of beta and resid_vol (as TLTS defines it)
  momentum      ln(close t-21 / close t-252): twelve months skipping the last one
  lt_reversal   ln(close t-252 / close t-1260): five years minus the latest one.
                NULL until mkt.eod holds five years for the name.
  liquidity     composite of share turnover (63-session mean volume / shares) and
                minus log Amihud (mean |return| / traded value). MAC3 also uses the
                bid-ask spread; Kite's daily candles carry none, so it is absent.
  idio_*        idiosyncratic return: daily return minus beta x market minus the
                cap-weighted peer-group move that day, summed over 1 / 5 / 21 / 63 /
                126 sessions, scaled by its cross-sectional RMS so 0 is "no
                stock-specific move" (TLTS centres these at zero return, not the mean).

Fundamental factors (Screener snapshot via fundamentals.py, NOT point-in-time):
  size          ln(market cap)
  midcap        -(size - c)^2 with c the mean size of market-cap ranks 101-250 (SEBI
                mid caps): a hump that peaks on the mid-cap band. See midcap().
  value         composite of valuation (B/P, S/P, FCF/P) and earnings yield (E/P,
                EBIT/EV). TLTS has forward earnings yield too; no consensus feed here.
  dividend_yield
  growth        composite of 5y sales CAGR and 5y profit CAGR (EPS CAGR when profit
                CAGR is undefined). MAC3 regresses on time and scales by assets and
                adds forward growth; Screener publishes CAGRs and there is no forecast.
  profitability composite of ROE, ROA and net margin
  leverage      composite of debt/book and debt/market cap. NULL for lenders
                (Screener's D/E counts deposits as debt, so a bank reads 6x).
                Debt/assets is not in the screener feed.
  quality       profitability, minus leverage, plus Piotroski F-score. MAC3 uses
                earnings variability where the F-score sits; five-year statement
                histories are not in the feed, and the F-score's accrual and
                stability tests are the closest available stand-in.

Every departure is a data limit, named so nobody reads these as MAC3 numbers.

PEERS
-----
The Snapshot compares a stock with its peer group: its industry from
momentum.sector_map when that industry has factor_min_peers estimation-universe
members, its broad sector otherwise. Peer averages are cap-weighted, like TLTS.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

import numpy as np
import polars as pl
import structlog
from psycopg.types.json import Jsonb

from app.config import Settings, get_settings
from app.db import connection, fetch_all, fetch_one

from . import fundamentals, loader

log = structlog.get_logger(__name__)

# key, label, group, one-line definition. The order is the display order.
FACTORS: list[tuple[str, str, str, str]] = [
    ("beta", "Beta", "style", "Sensitivity to NIFTY 500, 1y daily, Dimson-adjusted"),
    ("resid_vol", "Residual Vol", "style", "Volatility not explained by the market"),
    ("volatility", "Volatility", "style", "Beta and residual vol combined"),
    ("momentum", "Momentum", "style", "12-month return skipping the last month"),
    ("lt_reversal", "Long-Term Reversal", "style", "5-year return minus the last year"),
    ("liquidity", "Liquidity", "style", "Share turnover and Amihud price impact"),
    ("size", "Size", "fundamental", "Log market cap"),
    ("midcap", "Midcap", "fundamental", "Non-linear size: high for mid caps"),
    ("value", "Value", "fundamental", "B/P, S/P, FCF/P, E/P, EBIT/EV"),
    ("dividend_yield", "Dividend Yield", "fundamental", "Trailing dividend yield"),
    ("growth", "Growth", "fundamental", "5y sales and profit CAGR"),
    ("profitability", "Profitability", "fundamental", "ROE, ROA, net margin"),
    ("leverage", "Leverage", "fundamental", "Debt/book, debt/market cap; n/a for lenders"),
    ("quality", "Quality", "fundamental", "Profitability, low leverage, F-score"),
    ("idio_1d", "1D Idiosync Ret", "idio", "Stock-specific return, last session"),
    ("idio_1w", "1W Idiosync Ret", "idio", "Stock-specific return, 5 sessions"),
    ("idio_30d", "30D Idiosync Ret", "idio", "Stock-specific return, 21 sessions"),
    ("idio_90d", "90D Idiosync Ret", "idio", "Stock-specific return, 63 sessions"),
    ("idio_180d", "180D Idiosync Ret", "idio", "Stock-specific return, 126 sessions"),
]
KEYS = [f[0] for f in FACTORS]
IDIO_WINDOWS = {"idio_1d": 1, "idio_1w": 5, "idio_30d": 21, "idio_90d": 63, "idio_180d": 126}
MOM_SKIP, MOM_LONG, LTR_LONG = 21, 252, 1260


# --------------------------------------------------------------------- the math
def _finite(x: np.ndarray) -> np.ndarray:
    return np.isfinite(x)


def _robust_clip(v: np.ndarray, k: float = 5.0) -> np.ndarray:
    """Clip at median +/- k MADs. A percentile clip would flatten the top 1% of EVERY
    descriptor -- the 16 largest companies would share one Size exposure -- while
    this only binds on genuine outliers, like S/P of a shell with no market cap."""
    med = float(np.median(v))
    mad = float(np.median(np.abs(v - med))) * 1.4826
    return np.clip(v, med - k * mad, med + k * mad) if mad > 0 else v


def standardise(x: np.ndarray, w: np.ndarray | None = None, winsor: float = 3.0) -> np.ndarray:
    """Cap-weighted-mean, equal-weighted-std z-score, NaN where x is NaN."""
    x = np.asarray(x, dtype=float)
    out = np.full(x.shape, np.nan)
    ok = _finite(x)
    if ok.sum() < 3:
        return out
    v = _robust_clip(x[ok])
    ww = None if w is None else np.nan_to_num(np.asarray(w, dtype=float)[ok], nan=0.0)

    def z(a: np.ndarray) -> np.ndarray:
        mu = float(np.sum(ww * a) / ww.sum()) if ww is not None and ww.sum() > 0 else float(a.mean())
        sd = float(a.std())
        return (a - mu) / sd if sd > 0 else np.zeros_like(a)

    out[ok] = z(np.clip(z(v), -winsor, winsor))
    return out


def composite(parts: list[np.ndarray], w: np.ndarray | None = None, winsor: float = 3.0) -> np.ndarray:
    """Mean of the component z-scores each name has, re-standardised."""
    stack = np.vstack([np.asarray(p, dtype=float) for p in parts])
    n = _finite(stack).sum(axis=0)
    total = np.nansum(stack, axis=0)
    avg = np.where(n > 0, total / np.maximum(n, 1), np.nan)
    return standardise(avg, w, winsor)


def ewma_weights(n: int, halflife: int) -> np.ndarray:
    """Oldest first; the latest observation has weight 1."""
    return 0.5 ** (np.arange(n - 1, -1, -1) / halflife)


def market_model(
    R: np.ndarray, m: np.ndarray, halflife: int, min_obs: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-stock WLS of R[:, j] on [1, m_t, m_(t-1)].

    Returns (Dimson beta = b0 + b1, annualised residual vol, E) where
    E[t, j] = R[t, j] - b0 m_t - b1 m_(t-1): the return with the market taken out but
    alpha left in, because alpha IS stock-specific return.
    """
    T, N = R.shape
    m_lag = np.concatenate([[np.nan], m[:-1]])
    X = np.column_stack([np.ones(T), m, m_lag])
    base = _finite(m) & _finite(m_lag)
    wts = ewma_weights(T, halflife)
    beta = np.full(N, np.nan)
    rvol = np.full(N, np.nan)
    E = np.full((T, N), np.nan)
    for j in range(N):
        ok = base & _finite(R[:, j])
        k = int(ok.sum())
        if k < min_obs:
            continue
        sw = np.sqrt(wts[ok])
        coef, *_ = np.linalg.lstsq(X[ok] * sw[:, None], R[ok, j] * sw, rcond=None)
        res = R[ok, j] - X[ok] @ coef
        var = float(np.sum(wts[ok] * res**2) / wts[ok].sum()) * k / max(k - 3, 1)
        beta[j] = coef[1] + coef[2]
        rvol[j] = math.sqrt(var * 252)
        E[:, j] = R[:, j] - coef[1] * m - coef[2] * np.nan_to_num(m_lag)
    return beta, rvol, E


def neutralise(E: np.ndarray, groups: list[str | None], w: np.ndarray) -> np.ndarray:
    """Subtract each session's cap-weighted peer-group move (the market's for no group)."""
    out = E.copy()
    w = np.nan_to_num(w, nan=0.0)
    labels = np.array([g or "__market__" for g in groups], dtype=object)
    for g in np.unique(labels):
        cols = np.where(labels == g)[0]
        sub = E[:, cols]
        ww = np.where(_finite(sub), w[cols][None, :], 0.0)
        # Equal weight in a group where nobody has a cap, rather than dividing by 0.
        ww = np.where(ww.sum(axis=1, keepdims=True) > 0, ww, _finite(sub).astype(float))
        den = ww.sum(axis=1)
        mean = np.where(den > 0, np.nansum(np.nan_to_num(sub) * ww, axis=1) / np.maximum(den, 1e-12), 0.0)
        out[:, cols] = sub - mean[:, None]
    return out


def window_sum(E: np.ndarray, k: int, min_frac: float = 0.8) -> np.ndarray:
    tail = E[-k:]
    n = _finite(tail).sum(axis=0)
    need = 1 if k == 1 else math.ceil(min_frac * k)
    return np.where(n >= need, np.nansum(tail, axis=0), np.nan)


def rms_scale(x: np.ndarray) -> np.ndarray:
    """x / its cross-sectional RMS: a z-score centred on ZERO return, not the mean."""
    ok = _finite(x)
    if ok.sum() < 3:
        return np.full(x.shape, np.nan)
    lo, hi = np.percentile(x[ok], [1, 99])
    r = math.sqrt(float(np.mean(np.clip(x[ok], lo, hi) ** 2)))
    return x / r if r > 0 else np.full(x.shape, np.nan)


MIDCAP_RANKS = (101, 250)   # SEBI's mid-cap band: market-cap ranks 101-250


def midcap_centre(size_z: np.ndarray, mcap: np.ndarray) -> float:
    """Mean size exposure of the SEBI mid-cap band (ranks 101-250 by market cap), or
    the median exposure when fewer than 250 names carry a cap."""
    ok = _finite(size_z) & _finite(mcap) & (mcap > 0)
    order = np.argsort(-np.where(ok, mcap, -np.inf))
    lo, hi = MIDCAP_RANKS
    if ok.sum() >= hi:
        return float(np.mean(size_z[order[lo - 1:hi]]))
    return float(np.nanmedian(size_z)) if _finite(size_z).any() else 0.0


def midcap(size_z: np.ndarray, w: np.ndarray, centre: float, winsor: float = 3.0) -> np.ndarray:
    """A hump in size centred on the mid-cap band: -(size - centre)^2, standardised.

    Not Barra's non-linear size. Its cube-orthogonalised-to-size is an ODD function,
    ranking extremes rather than the middle. And a square orthogonalised with cap
    weights peaks at the cap-weighted centre, which in India is mega-cap territory
    (measured: 0.88 correlation with Size). Centring on ranks 101-250 is what a
    Midcap exposure has to mean on this market. It still correlates with Size, since
    the band sits above the median stock; read the two together.
    """
    hump = np.where(_finite(size_z), -((size_z - centre) ** 2), np.nan)
    return standardise(hump, w, winsor)


def _ln_ratio(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where((a > 0) & (b > 0), np.log(a / b), np.nan)
    return r


def _safe_div(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(_finite(a) & _finite(b) & (b != 0), a / b, np.nan)


# ----------------------------------------------------------------- data loading
def _matrix(bars: pl.DataFrame, days: list[dt.date], isins: list[str], col: str) -> np.ndarray:
    if bars.height == 0:
        return np.full((len(days), len(isins)), np.nan)
    wide = bars.pivot(on="isin", index="trade_date", values=col)
    frame = pl.DataFrame({"trade_date": days}).join(wide, on="trade_date", how="left")
    cols = [c if c in frame.columns else None for c in isins]
    return np.column_stack(
        [frame[c].cast(pl.Float64).to_numpy() if c else np.full(len(days), np.nan) for c in cols]
    ).astype(float)


def _index_closes(key: str, days: list[dt.date], s: Settings) -> np.ndarray:
    rows = fetch_all(
        "SELECT trade_date, close FROM mkt.index_daily WHERE index_key = %s "
        "AND trade_date BETWEEN %s AND %s",
        (key, days[0], days[-1]), settings=s,
    )
    by = {r["trade_date"]: r["close"] for r in rows}
    return np.array([by.get(d, np.nan) for d in days], dtype=float)


def _closes_near(isins: list[str], target: dt.date, s: Settings) -> dict[str, float]:
    """Each name's last close within ten days before `target` (a suspended name has
    no bar on the exact session)."""
    rows = fetch_all(
        """
        SELECT DISTINCT ON (isin) isin, c_adj
          FROM mkt.eod
         WHERE isin = ANY(%s) AND trade_date BETWEEN %s AND %s AND c_adj IS NOT NULL
         ORDER BY isin, trade_date DESC
        """,
        (isins, target - dt.timedelta(days=10), target), settings=s,
    )
    return {r["isin"]: r["c_adj"] for r in rows}


def peer_groups(isins: list[str], s: Settings) -> list[str | None]:
    smap = loader.load_sector_map(s)
    if smap.height == 0:
        return [None] * len(isins)
    cols = set(smap.columns)
    by = {r["isin"]: r for r in smap.to_dicts()}
    ind = [(by.get(i) or {}).get("industry") if "industry" in cols else None for i in isins]
    counts: dict[str, int] = {}
    for g in ind:
        if g:
            counts[g] = counts.get(g, 0) + 1
    out: list[str | None] = []
    for i, g in zip(isins, ind):
        if g and counts[g] >= s.factor_min_peers:
            out.append(g)
        else:
            out.append((by.get(i) or {}).get("broad_sector"))
    return out


# --------------------------------------------------------------------- compute
def compute(trade_date: dt.date | None = None, settings: Settings | None = None) -> dict:
    s = settings or get_settings()
    d = trade_date or loader.latest_trade_date(s)
    if d is None:
        raise RuntimeError("mkt.eod is empty")

    gated = loader.gated_universe(d, s)
    if gated.height == 0:
        raise RuntimeError(f"no securities passed the gate on {d}")
    isins = gated["isin"].to_list()
    N = len(isins)

    # MOM_LONG + 1 closes give 252 returns; the beta window is the last 252 of them.
    days = loader.trading_days(d, max(s.factor_beta_window, MOM_LONG) + 1, s)
    bars = loader.load_bars(isins, days[0], d, s)
    C = _matrix(bars, days, isins, "close")
    V = _matrix(bars, days, isins, "volume")
    M = _index_closes(s.factor_market_index, days, s)
    with np.errstate(divide="ignore", invalid="ignore"):
        R = C[1:] / C[:-1] - 1.0
        m = M[1:] / M[:-1] - 1.0
    R = R[-s.factor_beta_window:]
    m = m[-s.factor_beta_window:]

    # ---- fundamentals and cap weights
    fund, fund_as_of, fund_reason = fundamentals.fetch(s)
    if fund_as_of and (fund_as_of - d).days > 7:
        # A past session with today's book values is look-ahead, not history. The
        # price factors are point-in-time and still compute; these stay NULL.
        fund, fund_reason = {}, f"snapshot is {fund_as_of}, too new for {d}"
        fund_as_of = None
    F = [fund.get(i) or {} for i in isins]
    fcol = lambda k: np.array([f.get(k) if f.get(k) is not None else np.nan for f in F], dtype=float)  # noqa: E731
    last_close = np.array(gated["close"].to_list(), dtype=float)
    cmp = fcol("cmp")
    roll = _safe_div(last_close, cmp)
    # Roll Screener's cap to this session's close, unless the ratio says the two
    # prices are on different bases (an unadjusted split) -- then trust Screener's.
    roll = np.where(_finite(roll) & (roll > 0.67) & (roll < 1.5), roll, 1.0)
    mcap = fcol("market_cap") * roll
    w = np.where(_finite(mcap) & (mcap > 0), mcap, 0.0)
    groups = peer_groups(isins, s)
    z = lambda x: standardise(x, w, s.factor_winsor)  # noqa: E731

    raw: dict[str, np.ndarray] = {}
    exp: dict[str, np.ndarray] = {}

    # ---- beta, residual vol, volatility
    beta, rvol, E = market_model(R, m, s.factor_beta_halflife, s.factor_min_obs)
    raw["beta"], raw["resid_vol"] = beta, rvol
    exp["beta"], exp["resid_vol"] = z(beta), z(rvol)
    exp["volatility"] = composite([exp["beta"], exp["resid_vol"]], w, s.factor_winsor)

    # ---- momentum: close 21 sessions ago over close 252 ago
    T = C.shape[0]
    mom = _ln_ratio(C[T - 1 - MOM_SKIP], C[T - 1 - MOM_LONG]) if T > MOM_LONG else np.full(N, np.nan)
    raw["momentum"], exp["momentum"] = mom, z(mom)

    # ---- long-term reversal: needs five years of the calendar AND of the name
    long_days = loader.trading_days(d, LTR_LONG + 1, s)
    if len(long_days) == LTR_LONG + 1:
        c1 = _closes_near(isins, long_days[-1 - MOM_LONG], s)
        c5 = _closes_near(isins, long_days[0], s)
        a = np.array([c1.get(i, np.nan) for i in isins], dtype=float)
        b = np.array([c5.get(i, np.nan) for i in isins], dtype=float)
        ltr = _ln_ratio(a, b)
    else:
        ltr = np.full(N, np.nan)
    raw["lt_reversal"], exp["lt_reversal"] = ltr, z(ltr)

    # ---- liquidity
    L = s.factor_liquidity_window
    tv_cr = (C[-L:] * V[-L:]) / 1e7
    with np.errstate(divide="ignore", invalid="ignore"):
        amihud_t = np.where(tv_cr[1:] > 0, np.abs(R[-(L - 1):]) / tv_cr[1:], np.nan)
    n_ok = _finite(amihud_t).sum(axis=0)
    amihud =np.where(n_ok >= (L - 1) // 2, np.nansum(np.nan_to_num(amihud_t), axis=0) / np.maximum(n_ok, 1), np.nan)
    shares = _safe_div(fcol("market_cap") * 1e7, cmp)
    vol_mean = np.where(_finite(V[-L:]).sum(axis=0) >= L // 2,
                        np.nansum(np.nan_to_num(V[-L:]), axis=0) / np.maximum(_finite(V[-L:]).sum(axis=0), 1),
                        np.nan)
    turnover = _safe_div(vol_mean, shares)
    with np.errstate(divide="ignore", invalid="ignore"):
        log_turn = np.where(turnover > 0, np.log(turnover), np.nan)
        log_amihud = np.where(amihud > 0, np.log(amihud), np.nan)
    raw["turnover_pct"], raw["amihud"] = turnover * 100, amihud
    exp["liquidity"] = composite([z(log_turn), z(-log_amihud)], w, s.factor_winsor)

    # ---- idiosyncratic returns
    En = neutralise(E, groups, w)
    for key, k in IDIO_WINDOWS.items():
        x = window_sum(En, k)
        raw[key] = x * 100
        exp[key] = rms_scale(x)

    # ---- fundamentals
    with np.errstate(divide="ignore", invalid="ignore"):
        log_mcap = np.where(mcap > 0, np.log(mcap), np.nan)
    exp["size"] = z(log_mcap)
    exp["midcap"] = midcap(exp["size"], w, midcap_centre(exp["size"], mcap), s.factor_winsor)
    raw["mcap_cr"] = mcap

    mc = fcol("market_cap")
    bp = _safe_div(fcol("book_value"), cmp)
    sp = _safe_div(fcol("sales"), mc)
    fcfp = _safe_div(fcol("fcf_3y") / 3.0, mc)
    ep = _safe_div(fcol("pat"), mc)
    ebit_ev = fcol("earnings_yield") / 100.0
    raw.update(bp=bp, sp=sp, fcfp=fcfp, ep=ep, ebit_ev=ebit_ev)
    valuation = composite([z(bp), z(sp), z(fcfp)], w, s.factor_winsor)
    earn_yield = composite([z(ep), z(ebit_ev)], w, s.factor_winsor)
    exp["value"] = composite([valuation, earn_yield], w, s.factor_winsor)

    dy = fcol("dividend_yield")
    raw["dividend_yield"], exp["dividend_yield"] = dy, z(dy)

    pg = fcol("profit_cagr_5y")
    pg = np.where(_finite(pg), pg, fcol("eps_growth_5y"))
    raw["sales_cagr_5y"], raw["profit_cagr_5y"] = fcol("sales_cagr_5y"), pg
    exp["growth"] = composite([z(fcol("sales_cagr_5y")), z(pg)], w, s.factor_winsor)

    margin = _safe_div(fcol("pat"), fcol("sales")) * 100
    raw.update(roe=fcol("roe"), roa=fcol("roa"), net_margin=margin)
    exp["profitability"] = composite([z(fcol("roe")), z(fcol("roa")), z(margin)], w, s.factor_winsor)

    lender = np.array([f.get("sector_path") == "financial" for f in F])
    de = np.where(lender, np.nan, fcol("debt_to_equity"))
    d_mcap = _safe_div(de, fcol("pb"))
    raw["debt_to_equity"], raw["debt_to_mcap"] = de, d_mcap
    exp["leverage"] = composite([z(de), z(d_mcap)], w, s.factor_winsor)

    fs = fcol("f_score")
    raw["f_score"] = fs
    neg_lev = np.where(_finite(exp["leverage"]), -exp["leverage"], np.nan)
    exp["quality"] = composite([exp["profitability"], neg_lev, z(fs)], w, s.factor_winsor)

    rows = []
    detail: dict[str, dict[str, Any]] = {}
    for j, isin in enumerate(isins):
        rows.append({
            "trade_date": d, "isin": isin, "peer_group": groups[j],
            "mcap_cr": _f(mcap[j]), "in_estu": True,
            **{f"f_{k}": _f(exp[k][j]) for k in KEYS},
        })
        detail[isin] = {k: _f(v[j]) for k, v in raw.items()}

    with_fund = int(sum(1 for f in F if f))
    meta = {
        "names": N, "with_fundamentals": with_fund, "fundamentals_as_of": fund_as_of,
        "fundamentals_reason": fund_reason, "market": s.factor_market_index,
        "lt_reversal_available": bool(np.isfinite(ltr).any()),
    }
    log.info("factors_computed", trade_date=str(d), **{k: v for k, v in meta.items() if k != "fundamentals_as_of"})
    return {"trade_date": d, "rows": rows, "detail": detail, "meta": meta}


def _f(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, 6) if math.isfinite(f) else None


# --------------------------------------------------------------------- persist
_COLS = ["trade_date", "isin", "peer_group", "mcap_cr", "in_estu"] + [f"f_{k}" for k in KEYS]


def persist(result: dict, settings: Settings | None = None) -> int:
    """Replace the date's rows, prune old dates, replace the raw detail. One transaction."""
    s = settings or get_settings()
    d, rows, meta = result["trade_date"], result["rows"], result["meta"]
    ins = (f"INSERT INTO momentum.factor_exposure ({', '.join(_COLS)}) "
           f"VALUES ({', '.join(['%s'] * len(_COLS))})")
    with connection(s, writable=True) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM momentum.factor_exposure WHERE trade_date = %s", (d,))
        cur.executemany(ins, [tuple(r[c] for c in _COLS) for r in rows])
        cur.execute(
            """
            DELETE FROM momentum.factor_exposure WHERE trade_date < (
                SELECT min(trade_date) FROM (
                    SELECT DISTINCT trade_date FROM momentum.factor_exposure
                     ORDER BY trade_date DESC LIMIT %s) k)
            """,
            (s.factor_history_sessions,),
        )
        # Detail belongs to the latest date only; recomputing an older date must not
        # overwrite today's raw numbers with stale ones.
        latest = cur.execute("SELECT max(trade_date) AS d FROM momentum.factor_exposure").fetchone()
        if latest and latest["d"] == d:
            cur.execute("DELETE FROM momentum.factor_detail")
            cur.executemany(
                "INSERT INTO momentum.factor_detail (isin, trade_date, raw, fundamentals_as_of) "
                "VALUES (%s, %s, %s, %s)",
                [(i, d, Jsonb(r), meta["fundamentals_as_of"]) for i, r in result["detail"].items()],
            )
        cur.execute(
            """
            INSERT INTO momentum.factor_run (trade_date, names, with_fundamentals,
                                             fundamentals_as_of, detail)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (trade_date) DO UPDATE SET computed_at = now(),
                names = EXCLUDED.names, with_fundamentals = EXCLUDED.with_fundamentals,
                fundamentals_as_of = EXCLUDED.fundamentals_as_of, detail = EXCLUDED.detail
            """,
            (d, meta["names"], meta["with_fundamentals"], meta["fundamentals_as_of"],
             Jsonb({k: v for k, v in meta.items() if k != "fundamentals_as_of"})),
        )
    return len(rows)


# ----------------------------------------------------------------------- serve
def for_isin(isin: str, trade_date: dt.date | None = None,
             settings: Settings | None = None) -> dict | None:
    """The Snapshot block: exposures, cap-weighted peer averages, raw inputs, history.

    None when the factor job has not covered this name (outside the gated universe,
    or the table not built yet) -- the Snapshot then says so instead of showing zeros.
    """
    s = settings or get_settings()
    try:
        row = fetch_one(
            "SELECT * FROM momentum.factor_exposure WHERE isin = %s "
            "AND trade_date <= coalesce(%s, 'infinity'::date) ORDER BY trade_date DESC LIMIT 1",
            (isin, trade_date), settings=s,
        )
    except Exception as exc:  # noqa: BLE001 -- migration 014 not applied yet
        log.warning("factor_table_unavailable", error=type(exc).__name__)
        return None
    if row is None:
        return None
    d, group = row["trade_date"], row["peer_group"]
    peers = fetch_all(
        "SELECT * FROM momentum.factor_exposure WHERE trade_date = %s AND peer_group = %s "
        "AND isin <> %s AND in_estu",
        (d, group, isin), settings=s,
    ) if group else []
    detail = fetch_one(
        "SELECT raw, fundamentals_as_of FROM momentum.factor_detail WHERE isin = %s AND trade_date = %s",
        (isin, d), settings=s,
    )
    hist = fetch_all(
        f"SELECT trade_date, {', '.join('f_' + k for k in KEYS)} FROM momentum.factor_exposure "
        "WHERE isin = %s AND trade_date <= %s ORDER BY trade_date DESC LIMIT 130",
        (isin, d), settings=s,
    )
    hist.reverse()

    factors = []
    for key, label, group_kind, desc in FACTORS:
        v = row[f"f_{key}"]
        pv = [(p[f"f_{key}"], p["mcap_cr"] or 0.0) for p in peers if p[f"f_{key}"] is not None]
        wsum = sum(wt for _, wt in pv)
        peer_mean = (sum(x * wt for x, wt in pv) / wsum) if wsum > 0 else (
            sum(x for x, _ in pv) / len(pv) if pv else None)
        pctile = (sum(1 for x, _ in pv if x < v) / len(pv)) if (pv and v is not None) else None
        factors.append({
            "key": key, "label": label, "group": group_kind, "definition": desc,
            "exposure": v, "peer_mean": peer_mean, "active": (v - peer_mean)
            if (v is not None and peer_mean is not None) else None,
            "peer_pctile": pctile, "peer_n": len(pv),
        })
    return {
        "as_of": d.isoformat(),
        "peer_group": group,
        "peer_count": len(peers),
        "mcap_cr": row["mcap_cr"],
        "market": s.factor_market_index,
        "fundamentals_as_of": detail["fundamentals_as_of"].isoformat()
        if detail and detail["fundamentals_as_of"] else None,
        "factors": factors,
        "raw": detail["raw"] if detail else None,
        "history": {
            "dates": [h["trade_date"].isoformat() for h in hist],
            "series": {k: [h[f"f_{k}"] for h in hist] for k in KEYS},
        },
    }

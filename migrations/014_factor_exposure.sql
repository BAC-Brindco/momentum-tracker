-- Per-equity style factor exposures, in the manner of Bloomberg TLTS / PORT MAC3.
--
-- WHAT A ROW MEANS
-- Each f_* column is a z-score (sigma) of the security against the estimation universe
-- on trade_date: (x - cap-weighted mean) / equal-weighted std, winsorised at +/-3. So
-- 0 is the market-cap-weighted average stock and -1 is one standard deviation below it.
-- Composites (volatility, liquidity, value, growth, profitability, leverage, quality)
-- are the mean of their component z-scores, standardised again. momentum/factors.py
-- holds the definitions; DESIGN notes are in its docstring.
--
-- WHY WIDE AND real (float4)
-- ~2,800 names a day. One row per (date, isin) with float4 columns is ~200 bytes, so a
-- year of history is ~150 MB; a long (date, isin, factor) layout is ~5x that, and a
-- jsonb blob ~10x. Three significant figures is all a z-score has anyway.
--
-- NULL IS AN ANSWER
-- A NULL exposure means "not computable for this name", e.g. leverage for a lender
-- (deposits are not debt), long-term reversal without five years of prices, or any
-- fundamental factor for a name Screener does not cover. It is never zero-filled:
-- 0 claims "average", which is a different statement from "unknown".

CREATE TABLE IF NOT EXISTS momentum.factor_exposure (
    trade_date      date    NOT NULL,
    isin            text    NOT NULL,
    peer_group      text,             -- industry, or broad sector when the industry is thin
    mcap_cr         real,             -- the cap weight used, Rs crore
    in_estu         boolean NOT NULL DEFAULT true,
    f_beta          real,
    f_resid_vol     real,
    f_volatility    real,
    f_momentum      real,
    f_lt_reversal   real,
    f_liquidity     real,
    f_size          real,
    f_midcap        real,
    f_value         real,
    f_dividend_yield real,
    f_growth        real,
    f_profitability real,
    f_leverage      real,
    f_quality       real,
    f_idio_1d       real,
    f_idio_1w       real,
    f_idio_30d      real,
    f_idio_90d      real,
    f_idio_180d     real,
    PRIMARY KEY (trade_date, isin)
);
CREATE INDEX IF NOT EXISTS factor_exposure_isin_ix
    ON momentum.factor_exposure (isin, trade_date DESC);

-- The raw descriptors behind the latest run only (beta 1.12, P/B 3.4, ...), so the
-- Snapshot can show the number a z-score came from. Replaced on every run: history of
-- the raw inputs is recomputable and not worth the storage.
CREATE TABLE IF NOT EXISTS momentum.factor_detail (
    isin        text  PRIMARY KEY,
    trade_date  date  NOT NULL,
    raw         jsonb NOT NULL,
    fundamentals_as_of date
);

CREATE TABLE IF NOT EXISTS momentum.factor_run (
    trade_date   date        PRIMARY KEY,
    computed_at  timestamptz NOT NULL DEFAULT now(),
    names        integer,
    with_fundamentals integer,
    fundamentals_as_of date,
    detail       jsonb
);

ALTER TABLE momentum.factor_exposure ENABLE ROW LEVEL SECURITY;
ALTER TABLE momentum.factor_detail ENABLE ROW LEVEL SECURITY;
ALTER TABLE momentum.factor_run ENABLE ROW LEVEL SECURITY;

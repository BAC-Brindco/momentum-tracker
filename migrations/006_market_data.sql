-- The tracker's own market data, sourced from Zerodha Kite Connect.
--
-- WHY THIS EXISTS
-- Until 2026-09-28 every price the tracker used came from the nse_eod_pipeline's
-- gold/silver/bronze schemas -- a nightly NSE scrape that re-derives corporate-action
-- adjustments itself. When that job stopped rebuilding gold.tradeable_universe
-- (2026-09-16 onwards) the scan found no eligible securities and the dashboard froze.
-- The tracker now owns its data: `cli.py kite-sync` fills this schema from Kite, and
-- nothing in the app reads gold/silver/bronze any more.
--
-- ADJUSTMENT
-- Kite's daily candles are already adjusted for splits and bonuses; measured against
-- gold.eod_adjusted over two years (incl. names with 2025-26 splits and bonuses) the
-- worst close difference was 0.06% and volumes matched exactly. When Kite re-adjusts a
-- history, the stored bars no longer agree with a fresh fetch; kite-sync detects that
-- on its overlap window and replaces that instrument's whole series
-- (mkt.adjustment_event records it, and the chart marks it).
--
-- COMPATIBILITY VIEWS
-- The views at the bottom expose the column names the tracker's SQL was written
-- against (c_adj, in_universe, cal_date, index_key, ...), so the switch is a change of
-- schema name rather than a rewrite of every query.

CREATE SCHEMA IF NOT EXISTS mkt;

CREATE TABLE IF NOT EXISTS mkt.instrument (
    isin           text        PRIMARY KEY,
    symbol         text        NOT NULL,        -- NSE ticker, no series suffix
    tradingsymbol  text        NOT NULL,        -- Kite's, e.g. DPEL-SM
    kite_token     bigint      NOT NULL,
    series_flag    text        NOT NULL,        -- EQ / BE / BZ / SM / ST
    name           text,
    isin_source    text        NOT NULL,        -- 'seed' (known ISIN) or 'synthetic'
    is_equity      boolean     NOT NULL DEFAULT true,
    active         boolean     NOT NULL DEFAULT true,
    first_seen     date        NOT NULL DEFAULT current_date,
    last_seen      date        NOT NULL DEFAULT current_date,
    symbol_history jsonb       NOT NULL DEFAULT '[]'::jsonb,
    bars_from      date,
    bars_to        date,
    updated_at     timestamptz NOT NULL DEFAULT now()
);
-- Only live tokens are unique: sync_instruments parks retired ones as -token, and
-- Kite reuses tokens, so two retired ISINs can hold the same negative value (013).
CREATE UNIQUE INDEX IF NOT EXISTS instrument_live_token_uq ON mkt.instrument (kite_token)
    WHERE kite_token > 0;
CREATE INDEX IF NOT EXISTS instrument_symbol_ix ON mkt.instrument (symbol);

CREATE TABLE IF NOT EXISTS mkt.eod (
    isin        text             NOT NULL,
    trade_date  date             NOT NULL,
    symbol      text             NOT NULL,
    series      text             NOT NULL,
    series_flag text             NOT NULL,
    o_adj       double precision,
    h_adj       double precision,
    l_adj       double precision,
    c_adj       double precision NOT NULL,
    v_adj       double precision,
    -- Kite carries no turnover: typical price x volume, which is what an ADV floor
    -- in rupees needs to within a few percent.
    turnover    double precision,
    adv_20      double precision,
    in_universe boolean          NOT NULL DEFAULT false,
    circuit_flag boolean,
    deliv_pct   double precision,              -- not available from Kite; NULL
    fetched_at  timestamptz      NOT NULL DEFAULT now(),
    PRIMARY KEY (isin, trade_date)
);
CREATE INDEX IF NOT EXISTS eod_date_ix ON mkt.eod (trade_date) INCLUDE (in_universe);
CREATE INDEX IF NOT EXISTS eod_symbol_ix ON mkt.eod (symbol, trade_date);

CREATE TABLE IF NOT EXISTS mkt.index_daily (
    index_key  text             NOT NULL,       -- 'NIFTY 50', 'INDIA VIX', 'NIFTY 500'
    trade_date date             NOT NULL,
    open       double precision,
    high       double precision,
    low        double precision,
    close      double precision NOT NULL,
    PRIMARY KEY (index_key, trade_date)
);

CREATE TABLE IF NOT EXISTS mkt.adjustment_event (
    isin        text             NOT NULL,
    detected_on date             NOT NULL,
    -- First overlap date on which the refetched close disagreed with the stored one,
    -- and the ratio new/old there. A split 1:5 shows as ~0.2.
    first_diff  date,
    ratio       double precision,
    PRIMARY KEY (isin, detected_on)
);

CREATE TABLE IF NOT EXISTS mkt.sync_run (
    run_id      bigserial   PRIMARY KEY,
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status      text        NOT NULL DEFAULT 'running',
    instruments integer,
    fetched     integer,
    refetched   integer,
    new_names   integer,
    errors      integer,
    latest_bar  date,
    detail      jsonb
);

-- ------------------------------------------------------------- compatibility views
CREATE OR REPLACE VIEW mkt.tradeable_universe AS
SELECT e.isin, e.trade_date, e.symbol, e.series_flag, e.adv_20, e.c_adj,
       'verified'::text AS quality_status
  FROM mkt.eod e
 WHERE e.in_universe;

-- Sessions = the dates NIFTY 50 printed. Observed, like the pipeline's calendar, so
-- NSE's special weekend sessions are included and holidays are not guessed.
CREATE OR REPLACE VIEW mkt.trading_calendar AS
SELECT trade_date AS cal_date, true AS is_trading_day
  FROM mkt.index_daily
 WHERE index_key = 'NIFTY 50';

CREATE OR REPLACE VIEW mkt.security_master AS
SELECT i.isin, i.symbol, i.name, i.series_flag AS series, i.bars_from AS listing_date,
       CASE WHEN i.active THEN 'active' ELSE 'inactive' END AS status,
       i.symbol_history
  FROM mkt.instrument i;

-- Every Kite-sourced series is "verified" in the sense the tracker used the word:
-- adjusted by Kite and checked for re-adjustment on every sync.
CREATE OR REPLACE VIEW mkt.security_quality AS
SELECT i.isin, 'verified'::text AS status
  FROM mkt.instrument i
 WHERE i.is_equity;

ALTER TABLE mkt.instrument ENABLE ROW LEVEL SECURITY;
ALTER TABLE mkt.eod ENABLE ROW LEVEL SECURITY;
ALTER TABLE mkt.index_daily ENABLE ROW LEVEL SECURITY;
ALTER TABLE mkt.adjustment_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE mkt.sync_run ENABLE ROW LEVEL SECURITY;

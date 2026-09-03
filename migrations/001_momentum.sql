-- The app's own schema. Nothing here touches bronze/silver/gold.
--
-- Idempotency model: a scan is keyed by trade_date, so recomputing the same date
-- REPLACES it rather than appending a second opinion. candidate/signal_hit cascade
-- from scan_run, so a rerun cannot leave last run's candidates behind next to this
-- run's -- which would silently double-count portfolio heat.

CREATE SCHEMA IF NOT EXISTS momentum;

-- ---------------------------------------------------------------- sector mapping
-- silver.security_master.sector is 100% NULL, so classification is external.
-- Keyed on ISIN, not symbol: the source file is symbol-keyed but symbols change
-- (the pipeline learned this the hard way), so load-sectors resolves symbol ->
-- canonical ISIN through silver.security_master.symbol_history at load time and
-- stores the ISIN. match_score is kept so a weak fuzzy match stays visible.
CREATE TABLE IF NOT EXISTS momentum.sector_map (
    isin            text PRIMARY KEY,
    symbol          text NOT NULL,
    broad_sector    text,
    sector          text,
    broad_industry  text,
    industry        text,
    match_method    text,
    match_score     integer,
    confidence      text NOT NULL DEFAULT 'high',
    source          text NOT NULL,
    loaded_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT sector_map_confidence_ck CHECK (confidence IN ('high', 'low'))
);
CREATE INDEX IF NOT EXISTS sector_map_broad_ix ON momentum.sector_map (broad_sector);

-- -------------------------------------------------------------------- scan runs
CREATE TABLE IF NOT EXISTS momentum.scan_run (
    trade_date        date PRIMARY KEY,
    run_uid           text NOT NULL,
    config_hash       text NOT NULL,   -- so a cached scan can be told from a retuned one
    status            text NOT NULL,
    universe_rows     integer NOT NULL DEFAULT 0,
    gated_rows        integer NOT NULL DEFAULT 0,
    strong_rs_rows    integer NOT NULL DEFAULT 0,
    candidate_rows    integer NOT NULL DEFAULT 0,
    -- regime, denormalised so /api/regime is one row read
    regime_state      text,
    risk_multiplier   double precision,
    benchmark_symbol  text,
    index_close       double precision,
    index_sma200      double precision,
    index_vs_200dma   double precision,
    index_rising      boolean,
    breadth_pct       double precision,
    vix               double precision,          -- NULL: no feed exists (see config)
    vix_pctile        double precision,
    vix_status        text NOT NULL DEFAULT 'unavailable',
    notes             text,
    started_at        timestamptz NOT NULL DEFAULT now(),
    finished_at       timestamptz,
    CONSTRAINT scan_run_status_ck CHECK (status IN ('running', 'success', 'failed')),
    CONSTRAINT scan_run_regime_ck
        CHECK (regime_state IS NULL OR regime_state IN ('risk_on', 'neutral', 'risk_off'))
);

-- ------------------------------------------------------------------- candidates
CREATE TABLE IF NOT EXISTS momentum.candidate (
    trade_date      date NOT NULL REFERENCES momentum.scan_run(trade_date) ON DELETE CASCADE,
    isin            text NOT NULL,
    symbol          text NOT NULL,
    rank            integer NOT NULL,
    series_flag     text,
    quality_status  text NOT NULL,       -- always 'verified'; stored so the gate is auditable
    sector          text,
    sector_rank     integer,
    sector_median_rs double precision,
    close           double precision NOT NULL,
    rs_score        double precision,
    rs_pctile       double precision,
    high52          double precision,
    dist_52w_high   double precision,
    atr14           double precision,
    adv_20          double precision,
    extension_atr   double precision,
    vol_vs_median   double precision,
    sma20           double precision,
    sma100          double precision,
    sma200          double precision,
    rsi14           double precision,
    rsi2            double precision,
    adx14           double precision,
    chandelier      double precision,
    signals         text[] NOT NULL DEFAULT '{}',
    trader_sheet    boolean NOT NULL DEFAULT false,
    entry_ref       double precision,
    stop            double precision,
    one_r           double precision,
    shares          integer,
    position_value  double precision,
    pct_book        double precision,
    risk_amount     double precision,
    conviction      double precision,
    breach_flags    jsonb NOT NULL DEFAULT '[]'::jsonb,
    CONSTRAINT candidate_pk PRIMARY KEY (trade_date, isin),
    CONSTRAINT candidate_verified_ck CHECK (quality_status = 'verified')
);
CREATE INDEX IF NOT EXISTS candidate_rank_ix ON momentum.candidate (trade_date, rank);

-- ----------------------------------------------------------------- signal hits
CREATE TABLE IF NOT EXISTS momentum.signal_hit (
    trade_date  date NOT NULL REFERENCES momentum.scan_run(trade_date) ON DELETE CASCADE,
    isin        text NOT NULL,
    signal_name text NOT NULL,
    fired       boolean NOT NULL,
    entry_ref   double precision,
    stop        double precision,
    one_r       double precision,
    meta        jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT signal_hit_pk PRIMARY KEY (trade_date, isin, signal_name)
);
CREATE INDEX IF NOT EXISTS signal_hit_fired_ix
    ON momentum.signal_hit (trade_date, signal_name) WHERE fired;

-- Sectoral liquidity: FPI net investment per sector, plus DII market-wide.
--
-- SOURCE
--   Z:\nsdl_fpi -- a separate scraper of NSDL's public FPI/DII reports. Its outputs
--   are parquet files on disk, not tables in the pipeline database.
--
-- WHY SNAPSHOT IT HERE RATHER THAN READ THE PARQUET LIVE
--   Three reasons. The app writes only its own `momentum` schema, so owning this
--   table keeps that boundary intact. Querying a 455k-row parquet on every request
--   to render one strip is wasteful. And nsdl_fpi is explicitly work-in-progress --
--   its output schema will churn, and a snapshot means a churn breaks the loader
--   rather than the dashboard.
--
-- THE TWO GRANULARITIES ARE DIFFERENT AND MUST NOT BE MIXED
--   FPI sector flows are FORTNIGHTLY (NSDL publishes per half-month period).
--   DII flows are DAILY but have NO SECTOR BREAKDOWN -- NSDL reports them by
--   institution type, because the exchanges publish DII as an aggregate and no
--   custodial sector view exists behind it. So DII is stored market-wide only and is
--   labelled as such everywhere it surfaces. Splitting it across sectors pro-rata
--   would produce numbers that look sectoral and are entirely manufactured.

CREATE TABLE IF NOT EXISTS momentum.sector_flow (
    period_end    date NOT NULL,        -- last day of the fortnight the flow covers
    period_start  date,
    period_label  text NOT NULL,        -- e.g. "Net Investment August 01-15, 2026"
    report_date   date NOT NULL,        -- NSDL edition this came from
    nsdl_sector   text NOT NULL,        -- NSDL's own sector name, as published
    broad_sector  text,                 -- crosswalked to momentum.sector_map's taxonomy
    net_inr_cr    double precision,     -- net investment, INR crore. NEGATIVE = selling
    asset_group   text NOT NULL DEFAULT 'Equity',
    source        text NOT NULL,
    loaded_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT sector_flow_pk PRIMARY KEY (period_end, nsdl_sector, asset_group)
);

CREATE INDEX IF NOT EXISTS sector_flow_broad_ix
    ON momentum.sector_flow (broad_sector, period_end DESC);

-- DII, market-wide. Deliberately a SEPARATE table from sector_flow: putting it in
-- the same table with a NULL sector would invite a join that silently attributes a
-- market-wide number to whichever sector was being displayed.
CREATE TABLE IF NOT EXISTS momentum.market_flow (
    trade_date   date NOT NULL,
    investor     text NOT NULL,         -- 'DII' | 'FPI'
    instrument   text NOT NULL,         -- 'Equity' | ...
    net_inr_cr   double precision,
    gross_buy_inr_cr  double precision,
    gross_sell_inr_cr double precision,
    source       text NOT NULL,
    loaded_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT market_flow_pk PRIMARY KEY (trade_date, investor, instrument)
);

CREATE INDEX IF NOT EXISTS market_flow_investor_ix
    ON momentum.market_flow (investor, instrument, trade_date DESC);

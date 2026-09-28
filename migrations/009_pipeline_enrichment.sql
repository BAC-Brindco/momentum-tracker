-- Detail from the NSE pipeline, layered onto the Kite panel where the pipeline has it.
--
-- Kite is the source of record for prices (migration 006): the scan must never again
-- stop because the scrape did. But the pipeline, which still runs, carries things Kite
-- cannot: delivery %, NSE's own traded value, and the exchange's corporate-action
-- feed. kite-sync copies the first two onto mkt.eod when gold.eod_adjusted is present;
-- the corporate actions are read from silver.corp_action_event live. Everything that
-- uses them checks the table exists first, so a missing or broken pipeline means less
-- detail, never a failed scan.
ALTER TABLE mkt.eod ADD COLUMN IF NOT EXISTS turnover_nse double precision;
ALTER TABLE mkt.instrument ADD COLUMN IF NOT EXISTS review_date date;

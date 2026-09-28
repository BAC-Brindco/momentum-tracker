-- The review gate that replaced the pipeline's corporate-action verification.
--
-- Kite adjusts for splits and bonuses. It does not necessarily adjust a demerger or a
-- capital reduction: RAYMOND's May-2025 demerger is on Kite as a -42% day. A series
-- with a fake one-day crash in it poisons every lookback return that spans it, so any
-- instrument with a close-to-close move beyond `gap_limit` inside the lookback is held
-- out of the tradeable universe with the reason recorded. NSE price bands make a
-- genuine 40% day vanishingly rare; the 2025-03 -> 2026-09 panel had nine.
ALTER TABLE mkt.instrument ADD COLUMN IF NOT EXISTS review_reason text;

CREATE OR REPLACE VIEW mkt.tradeable_universe AS
SELECT e.isin, e.trade_date, e.symbol, e.series_flag, e.adv_20, e.c_adj,
       'verified'::text AS quality_status
  FROM mkt.eod e
  JOIN mkt.instrument i ON i.isin = e.isin
 WHERE e.in_universe AND i.review_reason IS NULL;

CREATE OR REPLACE VIEW mkt.security_quality AS
SELECT i.isin,
       CASE WHEN i.review_reason IS NULL THEN 'verified' ELSE 'review_gap' END AS status
  FROM mkt.instrument i
 WHERE i.is_equity;

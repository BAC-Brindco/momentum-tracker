-- PORT MAC3 alignment: Valuation and Earnings Yield as factors of their own (they were
-- only the two halves of Value), and Variability (a proxy -- see momentum/factors.py).
-- Nullable, like every statement factor: NULL before the latest session and for any
-- name Screener does not cover. Additive, so the code running before this ships keeps
-- working against the wider table.
ALTER TABLE momentum.factor_exposure
    ADD COLUMN IF NOT EXISTS f_valuation      real,
    ADD COLUMN IF NOT EXISTS f_earnings_yield real,
    ADD COLUMN IF NOT EXISTS f_variability    real;

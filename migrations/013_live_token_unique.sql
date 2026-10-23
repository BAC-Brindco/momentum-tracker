-- Replace the full unique index on mkt.instrument.kite_token with a partial one.
--
-- sync_instruments retires an instrument by negating its token. Kite reuses tokens,
-- so once a second ISIN holding a reused token retires, both carry the same negative
-- value and the full index fails the whole sync (2026-10-16: GFSTEELS and TIKONA
-- on 2836225). Uniqueness only matters for live (positive) tokens.
CREATE UNIQUE INDEX IF NOT EXISTS instrument_live_token_uq ON mkt.instrument (kite_token)
    WHERE kite_token > 0;
DROP INDEX IF EXISTS mkt.instrument_token_uq;

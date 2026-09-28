-- One-time: per-session series history for mkt.eod, from the pipeline panel it
-- replaced. Kite reports only an instrument's CURRENT series, so without this every
-- name that moved between EQ and BE/BZ would carry today's series across its whole
-- history, and back-dated scans would include or exclude it wrongly. Run once where
-- gold.eod_adjusted still exists; a no-op anywhere it does not. From here on kite-sync
-- records each new session's series as it happens and never rewrites old ones.
DO $$
BEGIN
    IF to_regclass('gold.eod_adjusted') IS NULL THEN
        RAISE NOTICE 'gold.eod_adjusted absent; nothing to seed';
        RETURN;
    END IF;
    UPDATE mkt.eod e
       SET series = g.series_flag,
           series_flag = g.series_flag,
           in_universe = (g.series_flag IN ('EQ', 'SM', 'ST') AND i.is_equity)
      FROM (SELECT DISTINCT ON (isin, trade_date) isin, trade_date, series_flag
              FROM gold.eod_adjusted
             ORDER BY isin, trade_date, in_universe DESC, series) g,
           mkt.instrument i
     WHERE e.isin = g.isin AND e.trade_date = g.trade_date AND i.isin = e.isin
       AND g.series_flag IN ('EQ', 'BE', 'BZ', 'SM', 'ST')
       AND e.series_flag IS DISTINCT FROM g.series_flag;
END $$;

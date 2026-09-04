-- Precomputed dashboard payloads, rebuilt once per scan.
--
-- WHY, WITH THE MEASUREMENT
-- Serving the dashboard live against Supabase cost 55 seconds, and 20 even after
-- connection pooling removed the handshake waste. What remained was per-query round
-- trips: /api/scan issued ten, and /api/history recomputed every indicator from ~790
-- bars on every request.
--
-- All of it was waste, because the answers change exactly ONCE A DAY, when the EOD
-- pipeline publishes. Recomputing per request pays a daily cost on every page view.
--
-- WHY A TABLE AND NOT AN IN-PROCESS CACHE
-- A dict in the web process would be lost on every deploy and every cold start --
-- and on a free instance that sleeps after 15 minutes idle, a cold start is the
-- common case rather than the rare one. It also could not be warmed by the pipeline,
-- which runs in a different process on a different machine. The cache has to outlive
-- the process that reads it, so it lives in the database the pipeline already writes.
--
-- STALENESS IS CHECKED, NOT ASSUMED
-- Each row records the trade_date it was built FOR, and the read path compares that
-- against the latest successful scan inside the same query. A missed build therefore
-- degrades to "slow but correct" rather than "fast and wrong" -- serving yesterday's
-- shortlist as though it were today's is the one outcome worse than being slow.
CREATE TABLE IF NOT EXISTS momentum.api_cache (
    route        text        PRIMARY KEY,
    trade_date   date        NOT NULL,
    payload      jsonb       NOT NULL,
    bytes        integer     NOT NULL,
    build_ms     integer,
    built_at     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS api_cache_date_idx ON momentum.api_cache (trade_date);

COMMENT ON TABLE momentum.api_cache IS
  'Dashboard payloads precomputed once per scan. Keyed by route, e.g. "regime", "scan", "history:INE0U4101014".';
COMMENT ON COLUMN momentum.api_cache.trade_date IS
  'The scan date this payload represents. The read path compares it to the latest successful scan and falls back to live computation on a mismatch.';

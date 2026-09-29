-- The intraday re-scan (momentum/intraday.py): one row per run during market hours.
--
-- PROVISIONAL, AND KEPT APART FROM THE OFFICIAL SCAN ON PURPOSE. Each run is the EOD
-- scan with Kite's forming bar appended as today's candle. It never writes
-- scan_run / candidate / signal_hit, so the official shortlist is still only the
-- 16:30 IST scan on closed bars, and a bad quote can never overwrite it.
--
-- `added` / `dropped` are measured against the previous successful run of the same
-- session, or against the official list of `base_date` for the first run of the day.
-- They drive the "shortlist changed" email.
CREATE TABLE IF NOT EXISTS momentum.live_scan (
    run_id       bigserial   PRIMARY KEY,
    run_at       timestamptz NOT NULL DEFAULT now(),
    session_date date        NOT NULL,          -- the forming session (today, IST)
    base_date    date        NOT NULL,          -- last closed session in mkt.eod
    status       text        NOT NULL,          -- success / failed / skipped
    quoted       integer,                       -- names with a live bar
    unquoted     integer,                       -- gated names Kite gave no quote for
    held_out     text[]      NOT NULL DEFAULT '{}',  -- quote disagrees with base close
    regime       jsonb,
    candidates   jsonb       NOT NULL DEFAULT '[]'::jsonb,
    added        text[]      NOT NULL DEFAULT '{}',
    dropped      text[]      NOT NULL DEFAULT '{}',
    compared_to  text,                          -- 'official <date>' or 'live run <id>'
    error        text,
    secs         double precision
);
CREATE INDEX IF NOT EXISTS live_scan_session_ix ON momentum.live_scan (session_date, run_at DESC);

-- How each live run was triggered: 'workflow_dispatch' (cron-job.org, the primary)
-- or 'schedule' (GitHub's backup cron). One "backup ran" email a day is keyed on it.
ALTER TABLE momentum.live_scan ADD COLUMN IF NOT EXISTS trigger text;

-- Every automated Kite login attempt. kite_auth.login() refuses to try again after
-- two failures in one IST day unless forced: Zerodha locks the account after a few
-- bad 2FA codes, and the live scan now retries the login every ~15 minutes.
CREATE TABLE IF NOT EXISTS momentum.kite_login_attempt (
    at     timestamptz NOT NULL DEFAULT now(),
    ok     boolean     NOT NULL,
    error  text
);
CREATE INDEX IF NOT EXISTS kite_login_attempt_at_ix ON momentum.kite_login_attempt (at DESC);

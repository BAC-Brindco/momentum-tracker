-- How the stored Kite token was obtained: 'totp' (the automated morning login,
-- momentum/kite_auth.py) or 'manual'. Shown by /api/live/status.
ALTER TABLE momentum.kite_session ADD COLUMN IF NOT EXISTS source text;

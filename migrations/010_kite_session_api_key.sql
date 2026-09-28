-- The Kite Connect app's API key, stored beside the day's token so the Render
-- dashboard needs no Kite configuration of its own. Not a secret: it appears in every
-- Kite login URL. The API SECRET is never stored here.
ALTER TABLE momentum.kite_session ADD COLUMN IF NOT EXISTS api_key text;

-- Today's Kite Connect access token, for the deployed dashboard's live quotes.
--
-- WHY A TABLE
-- A Kite token lasts one trading day and needs a human login each morning. The
-- workstation already does that login (Strategy_3's kite_session.py). The Render
-- container cannot keep a pasted token either: its disk is wiped on every cold start,
-- and on the free plan it sleeps after 15 idle minutes. So the workstation publishes
-- the token here (`cli.py push-kite-token`, over PUBLISH_DSN) and the dashboard reads
-- it, the same one-way direction every other cloud write already takes.
--
-- SENSITIVITY
-- The token grants the Kite API as that user until ~07:30 IST the next morning.
-- It lives in the `momentum` schema, which PostgREST does not expose. RLS is on with
-- no policy, and anon/authenticated are revoked, so only a direct database login can
-- read it.
CREATE TABLE IF NOT EXISTS momentum.kite_session (
    id           smallint    PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    access_token text        NOT NULL,
    user_name    text,
    saved_at     timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE momentum.kite_session ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON momentum.kite_session FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON momentum.kite_session FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'REVOKE ALL ON momentum.kite_session FROM authenticated';
    END IF;
END $$;

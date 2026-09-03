# Deploying the momentum tracker

Two machines, one direction.

```
  YOUR PC (NODE238)                          THE CLOUD
  ─────────────────                          ─────────
  nse-eod pipeline      19:00 IST
  full 2.6 GB panel
        │
        ▼
  momentum scan         19:45 IST
        │
        ▼
  momentum publish  ──── one-way ────►  Supabase Postgres
                                        (momentum schema, ~91k rows)
                                              ▲
                                              │ read-only
                                        Render web service
                                              │
                                              ▼
                                        Aman's browser (HTTPS + login)
```

The scan stays on your PC because that is where the 2.6 GB adjusted panel lives.
The cloud gets only the trailing window needed to *render*: ~91,000 rows instead of
3.78 million. Nothing in the cloud is ever read back as scan input, so a corrupted or
stale cloud copy cannot contaminate the source of truth.

---

## Step 1 — Supabase connection string (yours to fetch)

The schema is already applied to project **`nkgijsnxoejoejafpghl`**. What is missing
is the database password, which is not retrievable through the API — only resettable.

1. https://supabase.com/dashboard/project/nkgijsnxoejoejafpghl/settings/database
2. **Connection string → URI**, and pick the **Connection pooling** variant:
   ```
   postgresql://postgres.nkgijsnxoejoejafpghl:<PASSWORD>@aws-0-ap-northeast-2.pooler.supabase.com:6543/postgres
   ```
   If you do not know the password, **Reset database password** on that page. Nothing
   else uses this project, so a reset breaks nothing.

   > Use the **pooler** host on port 6543, not `db.<ref>.supabase.co`. The direct host
   > is IPv6-only on newer projects, so it resolves from some networks and not others —
   > an outage that presents as intermittent and wastes a day to diagnose.

3. Put it in `Z:\momentum_tracker\.env` (gitignored):
   ```
   PUBLISH_DSN=postgresql://postgres.nkgijsnxoejoejafpghl:...@aws-0-ap-northeast-2.pooler.supabase.com:6543/postgres
   ```

4. Dry run first — it needs no target and is safe at any time:
   ```
   .venv\Scripts\python.exe cli.py publish --dry-run
   ```
   Then for real:
   ```
   .venv\Scripts\python.exe cli.py publish
   .venv\Scripts\python.exe cli.py publish-status
   ```

The nightly job already calls this. `momentum_daily.bat` publishes even on nights the
panel has not advanced, because the cloud can be behind for reasons unrelated to the
panel — a first run, a network blip, a maintenance window.

---

## Step 2 — the two secrets Render needs

```
.venv\Scripts\python.exe cli.py users export
```

Prints one line of JSON containing scrypt **hashes** — never plaintext, so it cannot
be replayed as a password. It is still secret material: paste it into Render's
environment-variable UI, never into a repo, a ticket, or a chat.

This exists because a container has no persistent disk. `auth_users.json` is
gitignored (correctly — it holds hashes), the image is rebuilt from the repo, and the
filesystem resets on every deploy. Without `AUTH_USERS_JSON` the container would find
zero accounts.

> **Why that would be dangerous, and why it no longer is.** The gate arms itself by
> the *existence* of accounts and fails **open** when there are none, so a fresh clone
> cannot lock out its owner. In the cloud that would have meant: no file, no accounts,
> gate disarmed, dashboard public. Nothing would have looked broken. `app/login.py`
> now restricts fail-open to loopback and returns **503** on any other bind when no
> accounts are configured. A locked door that opens when the key is missing is not a
> door.

---

## Step 3 — create the Render service (yours; needs your account)

1. https://dashboard.render.com → **New** → **Blueprint**
2. Connect **`BAC-Brindco/momentum-tracker`**. Render reads `render.yaml` and
   provisions everything except the three secrets it is told not to sync.
3. Set these in the dashboard:

   | Variable | Value |
   |---|---|
   | `DATABASE_URL` | the same pooler URI from step 1 |
   | `AUTH_USERS_JSON` | the line from `users export` |
   | `AUTH_SECRET` | leave it — `generateValue` creates and persists one |

   Everything else (`HOST`, `AUTH_TRUSTED_PROXY`, `AUTH_COOKIE_SECURE`,
   `healthCheckPath`) comes from `render.yaml`.

4. Deploy. First build takes ~5 minutes (npm ci + pip install).

You get `https://momentum-tracker-XXXX.onrender.com`. Send that to Aman with his
password; he signs in as `aman.dhall@brindco.com`.

### Two things to expect

**Cold starts.** The free plan sleeps after ~15 minutes idle and takes ~50 seconds to
wake. For a dashboard opened once each morning, that is every morning. `plan: starter`
in `render.yaml` ($7/mo) removes it and changes nothing else.

**`AUTH_TRUSTED_PROXY=true` is what makes login work at all.** Render terminates TLS
at its edge and forwards plain HTTP to the container on `0.0.0.0` — exactly the shape
the transport check is built to refuse. Without that flag every login returns 403,
correctly, from what the app can see. It also switches the per-IP lockout onto
`X-Forwarded-For`: behind a proxy every request otherwise arrives from the *same*
address, so one person's eight fat-fingered attempts would lock out the other two.

Set it **only** when a TLS-terminating proxy really is in front. If the container were
directly reachable, any client could send `X-Forwarded-Proto: https` itself and walk
past the cleartext refusal.

---

## What the cloud can and cannot do

| | Your PC | Render |
|---|---|---|
| NSE scraping, CA adjustment | yes | **never** |
| Runs the scan | yes | **never** |
| Full 1,658-session panel, 3,188 ISINs | yes | no — 900 sessions, 60 ISINs |
| Chart any listed security | yes | only names that have been shortlisted |
| Can write to any database | yes | **no** — `PUBLISH_DSN` is deliberately unset there |

That last row is the point. A fully compromised container cannot alter the data it is
serving, nor the `publish_log` audit trail that says whether it is stale.

`DATABASE_URL` on Render should ideally be a role with `SELECT` on
`momentum`/`bronze`/`silver`/`gold` and nothing else. The app opens every session with
`default_transaction_read_only = on`, but that is the app policing itself; a read-only
role is the actual guarantee.

---

## The compatibility-view trick

`migrations/003_serving_slice.sql` stores the slice in `momentum.*` and then creates
views named `gold.eod_adjusted`, `silver.security_master`, `bronze.trading_calendar`
and so on, presenting those tables under the exact column names the app's SQL already
uses.

So **the app needs zero code changes to run in the cloud** — same queries, same
indicator code, only `DATABASE_URL` differs. The rejected alternative was a
"serving mode" branch inside every price query, which would have let the local chart
and the cloud chart disagree about the same security on the same day. Anything
provably identical cannot drift.

The cost, stated plainly: a view named `gold.eod_adjusted` in Supabase holds a
trailing subset, not the pipeline's panel. Every view carries a `COMMENT` saying so,
and `momentum.publish_log` records exactly what window was sent.

---

## Troubleshooting

| Symptom | Cause |
|---|---|
| 503, `X-Auth-Status: not-configured-refusing` | `AUTH_USERS_JSON` missing or malformed. Re-run `users export`. Fails closed on purpose. |
| Login returns 403 | `AUTH_TRUSTED_PROXY` not set, or you reached the container bypassing the HTTPS address. |
| Login succeeds then bounces back to the form | `AUTH_COOKIE_SECURE=true` without HTTPS — the browser silently drops a Secure cookie. |
| Everyone logged out after a deploy | `AUTH_SECRET` changed. It must be `generateValue` or a fixed value, not regenerated. |
| Shortlist populated, charts 404 | that ISIN was never shortlisted, so its bars were never published. Expected. |
| Dashboard stale, local fine | the publish failed. `cli.py publish-status`, and grep `[EXIT] publish` in `logs\momentum_daily_*.log`. |
| `could not translate host name` on publish | using `db.<ref>.supabase.co` instead of the pooler host. IPv6-only. |

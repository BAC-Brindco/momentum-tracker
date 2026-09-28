# Deploying the momentum tracker

```
  ┌─ your PC ─────────────┐        ┌─ the cloud, always on ──────────────────┐
  │                       │        │                                          │
  │  nse-eod pipeline     │        │   Supabase Postgres                      │
  │  full 88 GB DB        │        │   ~380 MB · 900 sessions · 3,224 names   │
  │       │               │        │        ▲              │                  │
  │  momentum scan        │        │        │              ▼                  │
  │       │               │        │        │        Render (free)            │
  │  momentum publish ────┼────────┼────────┘              │                  │
  │       19:45 IST       │        │                       ▼                  │
  │                       │        │   Cloudflare  ── momentum.brindco.com    │
  └───────────────────────┘        │        ▲                                 │
                                   │   keepalive Worker (cron, free)          │
                                   └──────────────────────────────────────────┘
```

**If your PC is off, the website stays up.** Login works, the shortlist renders, every
one of 3,224 names charts. What stops is *new* data — the scan is the only part still
on your machine, and only until the NSE-from-cloud question below is settled.

---

> **Data source, since 2026-09-28: Kite Connect, not the nse_eod_pipeline.**
> The tracker fills its own `mkt` schema (migration 006) with `cli.py kite-sync`, which
> runs in the *Daily momentum scan* workflow at 16:30 IST. The NSE pipeline's tables,
> where present, only add detail (delivery %, NSE turnover, corporate actions).
> **Kite login is automated:** the *Kite login* workflow logs in with TOTP at 07:45 IST
> (retry 08:30) for the tracker's OWN Kite app and stores the token with its API key in
> `momentum.kite_session`; Render and the scan read it there. GitHub secrets needed:
> `KITE_API_KEY`, `KITE_API_SECRET`, `KITE_USER_ID`, `KITE_PASSWORD`,
> `KITE_TOTP_SECRET`. Nothing runs on a workstation.

## Step 1 — Supabase connection string (yours to fetch)

The schema is applied to project **`nkgijsnxoejoejafpghl`**. The database password is
the missing piece, and it is not retrievable through the API — only resettable.

1. Open the project: https://supabase.com/dashboard/project/nkgijsnxoejoejafpghl
2. Click **Connect** (top bar). You get three options; take the **Session pooler**:

   | Option | Port | Use it? |
   |---|---|---|
   | Direct connection | 5432 | Works, but IPv6-only on projects created after early 2024 — resolves from some networks and not others |
   | **Session pooler** | **5432** | **Yes.** IPv4, and session state survives |
   | Transaction pooler | 6543 | **No.** See the warning below |

   It looks like this — copy it verbatim rather than assembling it, because the pooler
   hostname varies by project:
   ```
   postgresql://postgres.nkgijsnxoejoejafpghl:[YOUR-PASSWORD]@<region>.pooler.supabase.com:5432/postgres
   ```
   Replace `[YOUR-PASSWORD]`. Don't know it? **Settings → Database → Reset database
   password**. Nothing else uses this project, so a reset breaks nothing.

   > ### Do not use the transaction pooler (6543)
   >
   > `app/db.py` sets `default_transaction_read_only = on` and a `statement_timeout`,
   > then **commits**, then hands the connection out. A transaction pooler releases the
   > server connection *at that commit* — so those settings belong to a session that
   > no longer exists, and later statements can land on a connection that never saw
   > them.
   >
   > Nothing errors. The app keeps working. It just quietly stops being read-only on
   > `bronze`/`silver`/`gold`, which is the single mechanism making that a guarantee
   > rather than an intention. The comment in `db.py` — *"Applies for the life of the
   > session"* — silently becomes false.
   >
   > Separately, psycopg3 auto-prepares a statement after 5 executions, and transaction
   > pooling cannot hold server-side prepared statements. That surfaces as intermittent
   > `prepared statement already exists` once traffic picks up.

3. Into `Z:\momentum_tracker\.env` (gitignored):
   ```
   PUBLISH_DSN=postgresql://postgres.nkgijsnxoejoejafpghl:...@<region>.pooler.supabase.com:5432/postgres
   ```

4. Into **both** GitHub repos as an Actions secret named `DATABASE_URL`:
   - https://github.com/BAC-Brindco/nse-eod-pipeline/settings/secrets/actions
   - https://github.com/BAC-Brindco/momentum-tracker/settings/secrets/actions

   **New repository secret** → Name `DATABASE_URL` → paste the same string.

4. Dry run costs nothing and needs no target:
   ```
   .venv\Scripts\python.exe cli.py publish --dry-run
   ```
   Then the real thing. **The first run uploads ~1.95M rows (~380 MB)** and will take
   a while on a home connection; later runs send the same volume, because corporate-
   action adjustment is retroactive and a partial refresh would leave stale pre-split
   prices behind (see the note at the top of `momentum/publish.py`).
   ```
   .venv\Scripts\python.exe cli.py publish
   .venv\Scripts\python.exe cli.py publish-status
   ```

`momentum_daily.bat` already calls this at 19:45 IST — including on nights the panel
has not advanced, because the cloud can be behind for reasons unrelated to the panel.

---

## Step 2 — the two secrets Render needs

```
.venv\Scripts\python.exe cli.py users export
```

One line of JSON containing scrypt **hashes**, never plaintext, so it cannot be
replayed as a password. Still secret material: paste it into Render's environment
variable UI — not a repo, a ticket, or a chat.

This exists because a container has no persistent disk. `auth_users.json` is
gitignored (correctly — it holds hashes), the image is rebuilt from the repo, and the
filesystem resets on every deploy.

> **Why that mattered.** The gate arms itself by the *existence* of accounts and fails
> **open** when there are none, so a fresh clone cannot lock out its owner. In a
> container that would have meant zero accounts, gate disarmed, dashboard public —
> and nothing would have looked broken. `app/login.py` now restricts fail-open to
> loopback and returns **503** on any other bind with no accounts configured.

---

## Step 3 — Render (yours; needs your account)

1. https://dashboard.render.com → **New** → **Blueprint**
2. Connect **`BAC-Brindco/momentum-tracker`**. Render reads `render.yaml`.
3. Set the three values it is told not to sync:

   | Variable | Value |
   |---|---|
   | `DATABASE_URL` | the pooler URI from step 1 |
   | `AUTH_USERS_JSON` | the line from `users export` |
   | `AUTH_SECRET` | leave it — `generateValue` creates and persists one |

4. Deploy. First build ~5 minutes (`npm ci` + `pip install`).
5. Note the hostname it gives you, e.g. `momentum-tracker-a1b2.onrender.com`.

`HOST`, `AUTH_TRUSTED_PROXY`, `AUTH_COOKIE_SECURE` and `healthCheckPath` all come from
`render.yaml`. **`AUTH_TRUSTED_PROXY=true` is what makes login work at all** — Render
terminates TLS at its edge and forwards plain HTTP inside, so without it the transport
check refuses every password with 403, correctly, from what it can see.

---

## Step 4 — Cloudflare in front

### 4a. DNS, and the ordering trap

In Cloudflare DNS for `brindco.com`, add:

```
  Type: CNAME    Name: momentum    Target: momentum-tracker-a1b2.onrender.com
  Proxy status: DNS only   ← grey cloud, TEMPORARILY
```

Then in Render → your service → **Settings → Custom Domains** → add
`momentum.brindco.com` and wait for it to verify.

> **Add the domain with the proxy OFF, then turn it on.** Render issues a Let's
> Encrypt certificate using an HTTP-01 challenge against your hostname. With
> Cloudflare proxying, that challenge hits Cloudflare instead of Render and
> verification fails or hangs — a confusing failure that looks like a DNS problem.
> Grey cloud first, cert issued, then orange cloud.

Once Render shows the certificate as issued, switch the record to **Proxied** (orange).

### 4b. SSL mode — do not leave this on Flexible

Cloudflare → SSL/TLS → **Full (strict)**.

- **Flexible** makes the Cloudflare→Render leg **plain HTTP over the public internet**.
  Your users' passwords would be encrypted to Cloudflare and then travel in cleartext
  to Render. It also tends to produce redirect loops against an origin that already
  forces HTTPS.
- **Full (strict)** validates Render's Let's Encrypt certificate. Correct, and it works
  because Render issued a real one in step 4a.

### 4c. The keepalive Worker (this is what removes the cold start)

Render's free tier sleeps after 15 minutes idle and takes ~50 seconds to wake — which
lands on essentially every visit, because a dashboard is opened once a morning.

```
cd cloudflare\keepalive
# edit wrangler.toml: RENDER_ORIGIN = the onrender.com hostname from step 3
npx wrangler deploy
```

Cron triggers are **included on the Workers free plan** (100,000 requests/day; this
uses 90). The schedule is `*/10 1-15 * * *` — UTC only, which is **06:30–21:29 IST**,
before the market opens until well after anyone is still looking.

The window is deliberate rather than 24/7: Render grants **750 instance-hours per
month** and a calendar month is ~730 hours, so keeping it awake constantly would eat
the entire allowance and risk suspension. 15 hours a day is ~450 hours — comfortably
inside it. Outside the window the first visitor pays the cold start, which at 22:00 is
a fair trade.

It targets the **onrender.com** hostname, not `momentum.brindco.com`: a Worker
fetching a hostname on its own zone can loop back into the Workers runtime instead of
reaching the origin, which would keep the *Worker* warm and leave Render asleep — a
failure that reports success.

Check it with `npx wrangler tail`. `cold_start_observed: true` in the log means that
invocation woke a sleeping instance; a healthy steady state shows `false`.

---

## Step 5 — moving the pipeline to GitHub (the PC-free end state)

The target workflow is:

```
  GitHub Actions (cron)  ->  Supabase  ->  Cloudflare website
     fetch + adjust + scan     the data       reads Supabase
```

Two workflows are committed and ready:

| Workflow | Repo | Schedule | What it does |
|---|---|---|---|
| `eod-daily.yml` | `nse-eod-pipeline` | 13:30 UTC / 19:00 IST | probe NSE, `run-daily`, heartbeat, trim |
| `momentum-daily.yml` | `momentum-tracker` | 14:15 UTC / 19:45 IST | freshness gate, `recompute-scan`, `whats-new` |

The 45-minute gap is one full pipeline retry cycle (the pipeline retries 15 min x 3),
so a brief NSE outage has time to resolve before the scan reads the panel.

### This needs Supabase Pro. Here is the arithmetic.

`config.py` says gold is "a pure function of bronze + the factor table", so bronze has
to live in the cloud too or gold cannot be rebuilt. Measured bytes-per-row against the
real tables:

| Retention | bhav_raw | eod_adjusted | universe | + reference | total |
|---|---|---|---|---|---|
| 400 sessions | 551 MB | 820 MB | 201 MB | 150 MB | **1.7 GB** |
| 750 sessions | 963 MB | 1,421 MB | 339 MB | 150 MB | **2.9 GB** |
| 900 sessions | 1,118 MB | 1,647 MB | 394 MB | 150 MB | **3.3 GB** |

Supabase free is 500 MB; Pro is 8 GB at $25/month. Even the shallowest useful window
is three times the free tier.

**The free-tier alternative was considered and rejected.** It would mean a second,
leaner implementation of corporate-action adjustment in the cloud -- storing raw prices
plus factors and computing adjusted values in a view. That fits in ~390 MB. But
corporate-action adjustment is the highest-risk code in the system: a wrong cum_factor
produces prices that are plausible and wrong, every indicator computed from them is
wrong, and nothing looks broken. Two implementations of it is exactly the drift the
compatibility views were built to prevent. $25/month buys the version where the cloud
runs the same tested code as the workstation.

### The transition, and the collision to avoid

Supabase currently holds **views** named `gold.eod_adjusted`, `silver.security_master`
and so on, over `momentum.*` (migration 003). When the pipeline runs against Supabase
it will try to create **real tables** with those same names, and `CREATE TABLE` against
an existing view fails.

So the changeover is ordered, not simultaneous:

1. Upgrade the project to Pro.
2. `DROP VIEW` the eight compatibility views -- and only the views. The `momentum.*`
   tables underneath keep the published scan, so the dashboard stays up throughout.
3. Apply the pipeline's own migrations to create real `bronze`/`silver`/`gold`.
4. Backfill history from the workstation. `cli.py publish` is the tool; it moves ~1.95M
   rows and is the last thing it will ever be used for.
5. Enable the two workflows. Set `DATABASE_URL` as a repo secret in each.
6. Retire the nightly publish from `momentum_daily.bat`.

After step 5 there is no publisher and no views: the real medallion schema is in
Supabase, the scan reads gold and writes momentum in the same database, and the
website reads it unchanged. The workstation keeps the full 88 GB history as the
archive of record and is otherwise uninvolved.

---

## Step 5 — the open question: can the cloud fetch from NSE?

Everything above is PC-independent for *serving*. Making the daily **fetch**
PC-independent needs one fact nobody has yet: whether a cloud runner can reach NSE at
all. Your pipeline needs cookie warm-up and backoff to work from an Indian
**residential** IP (182.77.51.16, Bharti Airtel); a GitHub runner egresses as US/EU
Azure, and NSE's edge treats datacenter traffic differently.

Run it:

> https://github.com/BAC-Brindco/momentum-tracker/actions/workflows/probe-nse.yml
> → **Run workflow**

It tests the real endpoints on two runner images, reports the egress IP and country,
separates `BLOCKED` (403) from `not_published` (404), and **exits 0 either way** so a
block reads as a finding rather than a broken build. Local baseline from your desk:
**VIABLE**, 7/9 archives 200, cookie-gated API 200 after warm-up.

- **VIABLE** → port the pipeline to GitHub Actions cron. Nothing is left on your PC.
- **BLOCKED** → per your decision, the fetch stays on your PC. The website remains
  permanently up in the cloud and simply stops advancing when the machine is off.

---

## Division of labour

| | Your PC | The cloud |
|---|---|---|
| NSE scraping, CA adjustment | yes | not yet — pending the probe |
| Runs the scan | yes | not yet |
| Full history (1,658 sessions, 3,361 ISINs) | yes | no — 900 sessions, 3,224 ISINs |
| Chart any verified security | yes | **yes** |
| A name first shortlisted today | yes | **yes** — publish runs after the scan |
| Can write to any database | yes | **no** — `PUBLISH_DSN` is unset there |

That last row is the point: a fully compromised container cannot alter the data it
serves, nor the `publish_log` audit trail that says whether it is stale.

Ideally `DATABASE_URL` on Render is a role with `SELECT` on
`momentum`/`bronze`/`silver`/`gold` and nothing else. The app opens every session with
`default_transaction_read_only = on`, but that is the app policing itself; a read-only
role is the actual guarantee.

---

## The compatibility-view trick

`migrations/003_serving_slice.sql` stores the slice in `momentum.*`, then creates views
named `gold.eod_adjusted`, `silver.security_master`, `bronze.trading_calendar` and the
rest, presenting those tables under the exact column names the app's SQL already uses.

So **the app needs zero code changes to run in the cloud** — same queries, same
indicator code, only `DATABASE_URL` differs. The rejected alternative was a
"serving mode" branch inside every price query, which would have let the local chart
and the cloud chart disagree about the same security on the same day. Anything
provably identical cannot drift.

The cost, stated plainly: a view named `gold.eod_adjusted` in Supabase holds a
trailing 900-session subset, not the pipeline's 1,658. Every view carries a `COMMENT`
saying so, and `momentum.publish_log` records exactly what window was sent.

---

## Troubleshooting

| Symptom | Cause |
|---|---|
| 503, `X-Auth-Status: not-configured-refusing` | `AUTH_USERS_JSON` missing or malformed. Re-run `users export`. Fails closed on purpose. |
| Login returns 403 | `AUTH_TRUSTED_PROXY` not set, or you reached the origin bypassing the HTTPS address. |
| Login succeeds then bounces to the form | `AUTH_COOKIE_SECURE=true` without HTTPS — the browser silently drops a Secure cookie. |
| Everyone logged out after a deploy | `AUTH_SECRET` changed. Must be `generateValue` or fixed, never regenerated. |
| Cloudflare 525 / 526 | SSL mode is Full (strict) but Render's cert is not issued yet. Finish step 4a. |
| Cloudflare 524 | Origin took >100s. The keepalive Worker is not running, so a visit hit a cold start. |
| Redirect loop | SSL mode is Flexible. Set Full (strict). |
| Render domain won't verify | Proxy is on. Set the record to DNS only, verify, then re-enable. |
| Everyone locked out after one person's typos | `AUTH_TRUSTED_PROXY` unset, so all requests share the proxy's IP. |
| Dashboard stale, local fine | the publish failed. `cli.py publish-status`, and grep `[EXIT] publish` in `logs\momentum_daily_*.log`. |
| `could not translate host name` on publish | using `db.<ref>.supabase.co` instead of the pooler host. IPv6-only. |
| Free-tier hours exhausted mid-month | keepalive window too wide. Narrow the cron in `wrangler.toml`. |

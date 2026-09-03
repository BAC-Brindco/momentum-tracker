-- Serving slice: the trailing window this app needs to RENDER, published to a cloud
-- Postgres so the dashboard can run somewhere the pipeline does not.
--
-- =============================================================================
-- WHY THIS EXISTS AT ALL
-- =============================================================================
-- gold.eod_adjusted is 2,646 MB across 3.78M rows, 3,188 ISINs and 1,658 sessions.
-- A cloud database sized for that costs real money every month to serve a dashboard
-- three people open once a day. But only 60 ISINs have ever been shortlisted, and the
-- chart is only reachable by clicking a shortlist row, so the RENDERABLE subset is
-- tiny: ~60 names x ~900 sessions instead of 3.78M rows.
--
-- =============================================================================
-- THE DESIGN DECISION: COMPATIBILITY VIEWS, NOT AN ADAPTER LAYER
-- =============================================================================
-- The obvious approach is a "serving mode" branch in the app: read gold.eod_adjusted
-- locally, read momentum.eod_slice in the cloud. That was rejected. It would put a
-- second SQL path behind every price surface, and the two would drift -- the local
-- chart and the cloud chart would eventually disagree about the same security on the
-- same day, which is exactly the class of bug that destroys trust in a number.
--
-- Instead this migration recreates the pipeline's SHAPE. The slice tables live in
-- `momentum`, and thin views in `bronze` / `silver` / `gold` present them under the
-- column names the application's SQL already writes. The consequence is that the app
-- needs ZERO code changes to run in the cloud: same queries, same column names, same
-- indicator code, different DATABASE_URL. Anything provably identical cannot drift.
--
-- The cost of this choice, stated plainly: a view named `gold.eod_adjusted` here
-- holds a trailing subset, not the pipeline's full panel. Every view carries a
-- COMMENT saying so, and momentum.publish_log records exactly what window was sent.
-- Nothing outside this database should ever treat these views as the pipeline.
--
-- =============================================================================
-- WHY 900 SESSIONS AND NOT A ROUND NUMBER
-- =============================================================================
-- Not a guess. features.bars_required(settings) is 292 for the current config, and
-- history.build() loads bars_required + 500 = 792 sessions so SMA200 is non-null on
-- the first VISIBLE bar rather than 200 bars into the chart. 900 gives headroom for
-- config changes without a migration. Publishing less would silently produce charts
-- whose long averages start late -- a visible defect that looks like missing data.
--
-- =============================================================================
-- SECURITY POSTURE
-- =============================================================================
-- This project's `public` schema is shared with an unrelated pipeline whose anon key
-- is in other applications. So:
--   * every object lives in a NON-PUBLIC schema, which keeps it out of Supabase's
--     auto-generated REST API entirely;
--   * anon and authenticated are REVOKEd at the schema level, so no grant on any
--     future table in these schemas can accidentally expose one;
--   * RLS is enabled with ZERO policies, which denies by default, as a second
--     independent layer in case a schema is ever added to the exposed list;
--   * only service_role reaches this data, and that key is server-side only. The
--     browser never receives a database credential -- it talks to FastAPI, which
--     holds the key.
-- Two independent mechanisms, because one misconfiguration should not be enough.

-- =============================================================================
-- 0. schemas
-- =============================================================================
create schema if not exists momentum;

-- These three mirror the pipeline's medallion names ONLY so the app's existing SQL
-- resolves unchanged. They contain views over `momentum`, never base tables.
create schema if not exists bronze;
create schema if not exists silver;
create schema if not exists gold;

comment on schema momentum is
  'Momentum tracker serving slice. Trailing-window replica published from the '
  'workstation pipeline; NOT a source of truth. See momentum.publish_log.';
comment on schema gold is
  'Compatibility views over momentum.* so the app runs unmodified. Subsets, not the '
  'pipeline gold layer.';
comment on schema silver is
  'Compatibility views over momentum.* so the app runs unmodified. Subsets, not the '
  'pipeline silver layer.';
comment on schema bronze is
  'Compatibility views over momentum.* so the app runs unmodified. Subsets, not the '
  'pipeline bronze layer.';

-- =============================================================================
-- 1. price slice
-- =============================================================================
-- Column names are the PIPELINE's (o_adj, c_adj, v_adj, series_flag, in_universe) and
-- not friendlier ones, precisely so the views below are pure passthrough. A rename
-- here would mean a CASE or an alias in a view, which is where a mistake would hide.
drop table if exists momentum.eod_slice cascade;
create table momentum.eod_slice (
    isin            text        not null,
    trade_date      date        not null,
    symbol          text,
    series_flag     text,
    -- Adjusted, always. The pipeline's cum_factor is applied upstream, so a split is
    -- continuous here. Publishing raw prices would draw a 1:10 split as a 90% crash
    -- and every indicator computed from it would be wrong on both sides.
    o_adj           double precision,
    h_adj           double precision,
    l_adj           double precision,
    c_adj           double precision,
    v_adj           double precision,
    circuit_flag    boolean,
    -- Carried so gold.tradeable_universe can be a view rather than a second table.
    in_universe     boolean     not null default false,
    adv_20          double precision,
    -- Denormalised from security_quality so the universe view needs no join. The
    -- app's verified-gate reads this, so it must travel WITH the price row.
    quality_status  text,
    primary key (isin, trade_date, series_flag)
);
comment on table momentum.eod_slice is
  'Trailing ~900 sessions of corporate-action-adjusted bars for published ISINs only. '
  'A SUBSET of the pipeline gold.eod_adjusted, which has 3.78M rows.';

create index eod_slice_date_idx on momentum.eod_slice (trade_date);
create index eod_slice_isin_date_idx on momentum.eod_slice (isin, trade_date desc);

-- =============================================================================
-- 2. security identity + quality
-- =============================================================================
-- Published for the WHOLE master, not just shortlisted names, and that is deliberate:
-- the verified-gate has to be able to say "this ISIN exists and is NOT verified".
-- Publishing only verified names would make an unverified ISIN indistinguishable from
-- a typo, and the app would 404 where it should 403. At 5 short columns the whole
-- master is under a megabyte, so there is no reason to economise here.
drop table if exists momentum.security cascade;
create table momentum.security (
    isin            text primary key,
    symbol          text,
    name            text,
    series          text,
    listing_date    date,
    status          text,          -- security_master.status (listed/delisted/...)
    quality_status  text           -- security_quality.status ('verified' or not)
);
comment on table momentum.security is
  'Full security master + quality status. Complete, not subset: the gate must be able '
  'to distinguish an unverified ISIN from a nonexistent one.';
create index security_symbol_idx on momentum.security (symbol);

-- =============================================================================
-- 3. index levels (benchmark + India VIX)
-- =============================================================================
drop table if exists momentum.index_daily cascade;
create table momentum.index_daily (
    trade_date  date not null,
    index_key   text not null,
    index_name  text,
    open        double precision,
    high        double precision,
    low         double precision,
    close       double precision,
    primary key (index_key, trade_date)
);
comment on table momentum.index_daily is
  'Trailing window for the configured benchmark and India VIX only, not all ~100 NSE '
  'indices. India VIX prints ''-'' on some sessions upstream; those arrive as NULL.';

-- =============================================================================
-- 4. trading calendar
-- =============================================================================
-- Small enough to publish whole. Worth publishing rather than deriving: the pipeline
-- built this from OBSERVED sessions, so it includes the 8 weekend special sessions
-- NSE actually ran. A weekday rule in the cloud would silently drop those bars and
-- every window bounded by "N sessions" would be short by up to 8.
drop table if exists momentum.trading_calendar cascade;
create table momentum.trading_calendar (
    cal_date        date primary key,
    is_trading_day  boolean not null
);
comment on table momentum.trading_calendar is
  'Observed NSE sessions, published whole. Includes weekend special sessions that a '
  'weekday rule would miss.';

-- =============================================================================
-- 5. corporate actions (chart markers)
-- =============================================================================
-- The chart is on adjusted prices, so a split shows no jump -- correct, but it hides
-- that anything happened. These rows put the event back on the chart as a marker
-- without distorting the series.
drop table if exists momentum.corp_action_event cascade;
create table momentum.corp_action_event (
    isin            text not null,
    canonical_isin  text,
    ex_date         date not null,
    type            text,
    raw_purpose     text,
    factor_price    double precision,
    ratio_num       double precision,
    ratio_den       double precision,
    superseded_at   timestamptz,
    id              bigserial primary key
);
comment on table momentum.corp_action_event is
  'Price-affecting corporate actions for published ISINs, for chart markers. AGM/EGM '
  'and NO_ADJUST rows are filtered out by the app, not here.';
create index cae_isin_ex_idx on momentum.corp_action_event (isin, ex_date);
create index cae_canon_ex_idx on momentum.corp_action_event (canonical_isin, ex_date);

-- ISIN chaining. A face-value split REISSUES the ISIN, so an event filed under the
-- old identity belongs on the same continuous chart. Without this the marker for a
-- pre-split action would simply vanish from the cloud chart.
drop table if exists momentum.isin_link cascade;
create table momentum.isin_link (
    isin            text primary key,
    canonical_isin  text not null
);
comment on table momentum.isin_link is
  'ISIN -> canonical ISIN. A face-value split reissues the ISIN; this keeps a chart '
  'continuous across that boundary.';
create index isin_link_canon_idx on momentum.isin_link (canonical_isin);

-- =============================================================================
-- 6. compatibility views
-- =============================================================================
-- Each view exposes exactly the columns the app's existing SQL selects, so the
-- application is byte-identical between local and cloud.

-- app: SELECT g.isin, g.trade_date, g.o_adj, g.h_adj, g.l_adj, g.c_adj, g.v_adj,
--             g.circuit_flag ... ORDER BY g.isin, g.trade_date, g.in_universe DESC,
--             g.series
-- Note `series_flag AS series`: the pipeline's gold layer calls it `series` while the
-- universe calls it `series_flag`, and the app uses both spellings against different
-- tables. The alias reproduces that quirk instead of "fixing" it, because fixing it
-- would require an app change and this file exists to avoid exactly that.
create or replace view gold.eod_adjusted as
select isin, trade_date, symbol,
       series_flag as series,
       o_adj, h_adj, l_adj, c_adj, v_adj,
       circuit_flag, in_universe, adv_20, quality_status
  from momentum.eod_slice;
comment on view gold.eod_adjusted is
  'SUBSET of the pipeline table of the same name: published ISINs, trailing ~900 '
  'sessions. Shaped identically so the app needs no code change.';

-- app: SELECT u.isin, u.symbol, u.series_flag, u.adv_20, u.c_adj, u.quality_status
--       FROM gold.tradeable_universe u WHERE u.trade_date = ...
-- The in_universe filter is what makes this the GATED set, matching the pipeline's
-- semantics where the table itself only holds universe-bearing rows.
create or replace view gold.tradeable_universe as
select isin, trade_date, symbol, series_flag, adv_20, c_adj, quality_status
  from momentum.eod_slice
 where in_universe;
comment on view gold.tradeable_universe is
  'SUBSET. Only published ISINs appear, so this cannot be used to build a universe '
  'or compute a cross-sectional percentile. The cloud app never scans; it renders a '
  'scan published from the workstation.';

create or replace view silver.security_master as
select isin, symbol, name, series, listing_date, status from momentum.security;
comment on view silver.security_master is 'Complete master, republished. Not a subset.';

create or replace view silver.security_quality as
select isin, quality_status as status from momentum.security;
comment on view silver.security_quality is
  'Complete, republished. The verified-gate reads this; publishing a partial copy '
  'would turn an unverified name into a missing one.';

create or replace view silver.index_daily as
select trade_date, index_key, index_name, open, high, low, close
  from momentum.index_daily;
comment on view silver.index_daily is
  'SUBSET: the configured benchmark and India VIX only, trailing window.';

create or replace view bronze.trading_calendar as
select cal_date, is_trading_day from momentum.trading_calendar;
comment on view bronze.trading_calendar is 'Complete, republished.';

create or replace view silver.corp_action_event as
select isin, canonical_isin, ex_date, type, raw_purpose,
       factor_price, ratio_num, ratio_den, superseded_at
  from momentum.corp_action_event;
comment on view silver.corp_action_event is 'SUBSET: published ISINs only.';

create or replace view silver.isin_link as
select isin, canonical_isin from momentum.isin_link;
comment on view silver.isin_link is 'SUBSET: chains touching published ISINs.';

-- =============================================================================
-- 7. publish audit
-- =============================================================================
-- Without this, "the dashboard looks stale" is unanswerable: you cannot tell a failed
-- publish from a successful publish of stale input. Every run writes one row whether
-- it succeeded or not, so the failures are visible too -- a log that only records
-- successes is how a silent outage survives for a week.
drop table if exists momentum.publish_log cascade;
create table momentum.publish_log (
    id              bigserial primary key,
    started_at      timestamptz not null default now(),
    finished_at     timestamptz,
    status          text not null,          -- running | ok | failed
    trade_date      date,                   -- the scan date published
    source_max_date date,                   -- max(trade_date) at the SOURCE
    sessions        integer,                -- depth of the price window
    isins           integer,
    row_counts      jsonb,                  -- {table: rows} actually written
    error           text
);
comment on table momentum.publish_log is
  'One row per publish attempt, successes AND failures. The dashboard reads the most '
  'recent row to decide whether to show a staleness warning.';

-- =============================================================================
-- 8. lock it down
-- =============================================================================
revoke all on schema momentum, bronze, silver, gold from anon, authenticated;
revoke all on all tables in schema momentum from anon, authenticated;
revoke all on all tables in schema bronze from anon, authenticated;
revoke all on all tables in schema silver from anon, authenticated;
revoke all on all tables in schema gold from anon, authenticated;

-- Future objects too. Without this a later CREATE TABLE could inherit a default
-- grant and quietly become readable.
alter default privileges in schema momentum revoke all on tables from anon, authenticated;
alter default privileges in schema bronze  revoke all on tables from anon, authenticated;
alter default privileges in schema silver  revoke all on tables from anon, authenticated;
alter default privileges in schema gold    revoke all on tables from anon, authenticated;

-- RLS with no policies = deny by default. Second independent layer.
alter table momentum.eod_slice          enable row level security;
alter table momentum.security           enable row level security;
alter table momentum.index_daily        enable row level security;
alter table momentum.trading_calendar   enable row level security;
alter table momentum.corp_action_event  enable row level security;
alter table momentum.isin_link          enable row level security;
alter table momentum.publish_log        enable row level security;

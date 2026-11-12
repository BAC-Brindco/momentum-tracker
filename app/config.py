"""Configuration. Everything tunable lives here; nothing tunable lives in code.

All values are overridable from .env. The signal thresholds are config rather than
constants on purpose: the point of a scanner is that you retune it without editing
the signal modules, and a threshold buried in a module is a threshold nobody
revisits.
"""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[1]

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    @model_validator(mode="before")
    @classmethod
    def _empty_env_means_unset(cls, data):
        """Treat an empty-string environment variable as absent.

        WHY THIS IS NECESSARY, not merely tidy. In GitHub Actions,
        `${{ vars.BOOK_VALUE }}` on an UNDEFINED repository variable does not omit the
        env var -- it substitutes an empty string. So the runner exports
        BOOK_VALUE="" and pydantic then tries to parse '' as a float:

            ValidationError: 2 validation errors for Settings
            book_value
              Input should be a valid number, unable to parse string as a number
              [type=float_parsing, input_value='', input_type=str]

        The scan died on that. The value was not missing -- it was present and empty,
        which is a different thing and a worse one, because the default never got a
        chance to apply.

        Applied to EVERY field rather than the two that broke, because the trap
        recurs with any `${{ vars.X }}` reference and the next one would fail the same
        way. An empty string is never a meaningful value for any setting here: not for
        a number, and not for a DSN or a symbol either, where '' would be worse than
        the default.
        """
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if not (isinstance(v, str) and v == "")}
        return data

    # ------------------------------------------------------------------ database
    # The nse-eod pipeline's Postgres. This app is READ-ONLY on bronze/silver/gold
    # and writes only its own `momentum` schema; db.py enforces that per connection.
    database_url: str = Field(
        default="postgresql://nse:nsepipe_local_dev@127.0.0.1:5434/nse_eod"
    )
    db_pool_min: int = 1
    db_pool_max: int = 4
    db_statement_timeout_s: int = 120

    # -------------------------------------------------------------------- server
    host: str = "127.0.0.1"          # HOST=0.0.0.0 to reach it over Tailscale later
    port: int = 8000

    # --------------------------------------------------------------------- cache
    # Serve precomputed dashboard payloads from momentum.api_cache instead of
    # recomputing per request. Measured against Supabase: a full dashboard load was
    # 55s live, 20s after connection pooling, and one row read per endpoint cached.
    #
    # The answers change once a day, when the EOD pipeline publishes -- so
    # recomputing per request pays a daily cost on every page view.
    #
    # Set false to force live computation everywhere, which is the right setting while
    # debugging a payload: a cached answer would hide the change you just made.
    cache_enabled: bool = True

    # ------------------------------------------------------------------- publish
    # The cloud database this workstation pushes its serving slice to. Unset means
    # "do not publish", which is the correct default: a machine with no cloud target
    # should not fail its nightly job over a feature it does not use.
    #
    # This is a SECRET (it embeds the database password) and belongs only in .env.
    # Use Supabase's SESSION pooler, port 5432. NOT the transaction pooler on 6543.
    #
    # This is not a preference. db.py sets `default_transaction_read_only = on` and a
    # statement_timeout, then COMMITS, then hands the connection out. A transaction
    # pooler releases the server connection at that commit, so those SETs belong to a
    # session that no longer exists and every later statement may land somewhere that
    # never saw them. Nothing errors -- the app just quietly stops being read-only on
    # the pipeline schemas, which is the one guarantee it is built around.
    #
    # psycopg3 also auto-prepares a statement after 5 executions, and transaction
    # pooling cannot hold server-side prepared statements; that shows up as
    # intermittent "prepared statement already exists" once traffic picks up.
    #
    # The direct db.<ref>.supabase.co host would also work, but it is IPv6-only on
    # projects created after early 2024, so it resolves from some networks and not
    # others -- a failure that presents as intermittent.
    publish_dsn: str | None = None

    # Sessions of price history to publish. NOT a round number: features.bars_required
    # is 292 for this config and history.build() loads bars_required + 500 = 792, so
    # anything below 792 makes SMA200 start late on the left edge of every chart. 900
    # is that floor plus headroom for a config change.
    publish_sessions: int = 900

    # Hours after which the dashboard shows a staleness banner. 30, not 24, because a
    # Monday morning is legitimately ~60 hours from Friday's publish while a weekday
    # gap beyond 30 means a run was missed. The weekend case is handled by comparing
    # trade dates, not this number.
    publish_stale_hours: float = 30.0

    # ---------------------------------------------------------------------- auth
    # The gate is ARMED by the existence of accounts, not by a flag: with no users
    # in auth_users.json the dashboard stays open, so adding the first account is
    # what turns protection on. That avoids shipping a state where the owner is
    # locked out of their own tool before they can create a login.
    auth_session_hours: int = 12
    auth_max_attempts: int = 8       # failed logins per IP before lockout
    auth_lockout_minutes: int = 15

    # Set true ONLY behind TLS. On plain HTTP the browser silently drops a Secure
    # cookie and the login appears to succeed but never sticks.
    auth_cookie_secure: bool = False

    # Accepting a password over a non-loopback plain-HTTP bind puts it on the wire
    # in cleartext. That requires an explicit decision, so login REFUSES unless this
    # is set. TLS or Tailscale is the real answer; this is the override.
    auth_insecure_transport: bool = False

    # Set true when a TLS-terminating reverse proxy sits in front (Render, Fly,
    # Cloudflare, nginx). Such a host decrypts at its edge and forwards PLAIN HTTP to
    # the container on 0.0.0.0 -- exactly the shape the transport check refuses --
    # even though the connection the user's browser made really was encrypted.
    #
    # With this set, the gate trusts `X-Forwarded-Proto: https` as proof of TLS and
    # `X-Forwarded-For` as the client's real address.
    #
    # ONLY set it when a proxy really is in front. If the container is directly
    # reachable, any client can simply send `X-Forwarded-Proto: https` itself and the
    # cleartext refusal is bypassed by anyone who reads this file.
    auth_trusted_proxy: bool = False

    # ---------------------------------------------------------------------- book
    book_value: float = 10_000_000.0
    risk_pct: float = 0.005

    # ------------------------------------------------------------------ universe
    # Series eligible as candidates. Mirrors the pipeline's universe rule
    # (EQ main board + SM/ST SME platform); the pipeline already excludes BE/BZ.
    universe_series: list[str] = ["EQ", "SM", "ST"]
    adv_floor: float = 10_000_000.0          # Rs 1 crore 20-day average traded value
    price_floor: float = 20.0                # avoids sub-Rs-20 tick-noise names
    adv_floor_sme: float | None = None       # set to tighten SM/ST only; None = use adv_floor
    min_history_bars: int = 260              # need 252 for the 52w high, plus slack

    # ----------------------------------------------------------------- benchmark
    # The real Nifty 50 index level, read from mkt.index_daily (see
    # benchmark_table below). The pipeline populates it from NSE's all-index close
    # file, which the equity bhavcopy does not contain.
    #
    # HISTORY, so the swap back is understood: this was NIFTYBEES, a tradeable ETF,
    # because no index series existed anywhere in the DB -- fo_gold.continuous_futures
    # is a partial backfill and FUTIDX carries underlying_price on 3 rows. An ETF also
    # has in_universe=False (INF* ISINs are excluded as ETF/MF), so that path fetches
    # BY SYMBOL and bypasses the universe gate. Both paths still work; see
    # loader.load_benchmark.
    benchmark: str = "NIFTY 50"

    # RESOLVED 2026-09-03: the pipeline now ingests NSE's all-index close file
    # (nsearchives .../ind_close_all_<DDMMYYYY>.csv) into mkt.index_daily, which
    # carries the real Nifty 50 level. BENCHMARK therefore points at the index and
    # this flag is false, so the ETF-proxy caveat no longer renders.
    #
    # Kept as a flag rather than deleted: pointing BENCHMARK back at a tradeable
    # symbol (NIFTYBEES, or a sector ETF) is still legitimate, and it must re-raise
    # the caveat when it happens. An ETF's NAV premium/discount widens under stress
    # in the direction that matters -- a discount makes the proxy look weaker than
    # the index precisely around the risk-off boundary -- so the error is correlated
    # with the decision, not merely noise.
    benchmark_is_proxy: bool = False

    # Where to read the benchmark from.
    #   set   -> a table with (trade_date, close) keyed by benchmark_index_key
    #   unset -> mkt.eod by symbol (the tradeable-proxy path)
    # Mirrors the vix_table hook below so both sources are swapped the same way.
    benchmark_table: str | None = "mkt.index_daily"
    benchmark_index_key: str | None = "NIFTY 50"

    # ------------------------------------------------------------ regime policy
    # HOW THE REGIME INPUTS COMBINE. This is an OPEN QUESTION, not a solved one.
    #
    # "min"   (DEFAULT) reproduces the behaviour this app shipped with: an extreme
    #         state requires the inputs to AGREE, and any disagreement degrades to
    #         neutral. Note this is min-with-confirmation, NOT an elementwise min.
    # "blend" scores each input and averages, so a strong input can offset a weak
    #         one. Assumes the inputs are substitutable.
    # "veto"  elementwise min: any single risk_off input forces risk_off. Assumes
    #         each input can independently disqualify. Strictly more conservative.
    #
    # min vs blend vs veto is UNRESOLVED and is to be settled by a regime backtest,
    # not by preference. Each encodes a different claim about how trend and breadth
    # relate, and none of those claims has been tested here. Switching policy
    # RELOCATES the arbitrariness rather than removing it: "veto" is not more
    # rigorous for being more conservative, it is a different untested assumption.
    #
    # Changing this CHANGES POSITION SIZES (via risk_multiplier). On the data this
    # app was built against, "min" and "blend" both return neutral (x0.5) while
    # "veto" returns risk_off (x0.0) and sizes every candidate to zero.
    regime_policy: str = "min"

    # ----------------------------------------------------------------------- VIX
    # RESOLVED 2026-09-03. India VIX now has a real daily series: the pipeline
    # ingests NSE's all-index close file into mkt.index_daily, which carries
    # "INDIA VIX" with full OHLC back to 2020-01-01.
    #
    # What was NOT used, and why -- so nobody re-treads it:
    #   * fo_bronze INDIAVIX rows are FUTIVX, i.e. VIX *futures* from a product NSE
    #     delisted in 2015 (coverage 2014-02 to 2015-04). A futures price is not the
    #     index level.
    #   * /api/historical/vixhistory returns 503. Dead endpoint.
    #   * /api/allIndices does carry INDIA VIX but is an INTRADAY snapshot; using it
    #     would record a mid-session print as the daily close.
    vix_table: str | None = "mkt.index_daily"
    vix_symbol: str | None = "INDIA VIX"

    # "Extreme" = at or above this percentile of the trailing window. 0.85 is a round
    # number, not a fitted one: it has not been validated against outcomes, and the
    # same caveat applies as to regime_policy -- a backtest should set it.
    vix_extreme_pctile: float = 0.85
    vix_pctile_window: int = 252

    # Trading sessions in the shortlist sparkline. 60 shows a Donchian base AND
    # the break out of it; a short window would show a line going up and say nothing.
    sparkline_sessions: int = 60

    # ------------------------------------------------------- sectoral liquidity
    # Root of the nsdl_fpi scraper's output (parquet). Snapshotted into
    # momentum.sector_flow / market_flow by `momentum load-flows`; see flows.py for
    # why it is snapshotted rather than read live.
    # No default: the flows are scraped and loaded in the cloud by the "NSDL FPI
    # flows" workflow (`load-flows --path .nsdl/out`). A workstation path here meant
    # anything that ran load-flows without --path looked at a local drive.
    flows_root: Path | None = None
    # NSDL editions to keep. Measured: each edition restates the prior fortnight, so
    # editions and distinct periods come out roughly 1:1 -- 60 editions gives ~60
    # fortnights, about 2.5 years, which is enough for the per-sector history chart to
    # show a full flow cycle rather than a couple of months. The archive holds 325.
    flow_editions: int = 60

    # ------------------------------------------- fortnightly FPI freshness check
    # The sector panel is FORTNIGHTLY, which makes staleness invisible: a panel
    # showing "August 01-15" looks exactly as authoritative in mid-September as it
    # did in mid-August. So the app derives which period NSDL should have published
    # by now and says so when the loaded one is behind.
    #
    # The lag exists because NSDL publishes a few days AFTER the period closes. A
    # check with no lag would declare the panel stale every 1st and 16th and be
    # ignored within a week. 7 days is deliberately generous: the purpose is to catch
    # a load that stopped running, not to race the publisher by a day.
    flows_publication_lag_days: int = 7

    # A dated one-off verification, requested 2026-09-11: confirm the fortnightly FPI
    # load advances BY ITSELF on the first period boundary after the cloud scrape went
    # live (.github/workflows/nsdl-flows.yml, weekdays 14:00 UTC). Before this the
    # panel was fed by hand from the workstation share, so it had never been observed
    # crossing a boundary unattended.
    #
    # The banner it drives is NOT gated on this date -- the staleness check above is
    # general and keeps working forever. This only adds the note saying a deliberate
    # check is due, so set it to None once the check has been done and the answer is
    # known. Leaving it set is harmless; the note simply keeps appearing.
    flows_check_on: dt.date | None = dt.date(2026, 9, 15)

    # -------------------------------------------------------------------- sector
    # mkt.security_master.sector is 100% NULL (0 of 7,083), so sectors come from
    # an external classification loaded into momentum.sector_map by
    # `momentum load-sectors`. Unmapped names get sector=NULL and are EXCLUDED from
    # sector ranking -- never bucketed into an "Unknown" sector, which would invent
    # a peer group that could top the ranking.
    # No default: the sector map already lives in the cloud DB (momentum.sector_map).
    # Reloading it is `load-sectors --path <xlsx>`, from wherever the workbook is.
    sector_source_xlsx: Path | None = None
    sector_min_match_score: int = 70    # below this the row is dropped entirely
    sector_low_confidence_below: int = 95
    min_sector_members: int = 10        # a thinner sector has no meaningful median RS

    # ------------------------------------------------ trendlines and chart patterns
    # momentum/patterns.py. Every one of these is a judgement about how loose a shape
    # may be before it stops being that shape. Loosen them and every chart contains
    # every pattern; tighten them and none does. None is fitted to outcomes -- they
    # are the conventional definitions made explicit so they can be argued with.
    pattern_lookback: int = 250          # sessions searched, ~1 year
    pattern_tol_atr: float = 0.5         # "same level" tolerance, in ATRs
    pattern_min_sep: int = 8             # min bars between the two halves of a shape
    pattern_max_sep: int = 120           # beyond this two extremes are unrelated
    pattern_min_height_atr: float = 1.5  # a shape flatter than this is a range
    pattern_shoulder_tol_atr: float = 1.0  # how level H&S shoulders must be
    pattern_max: int = 10                # drawn at once; overlap is already excluded
    # How far along the pivot list a boundary or a triple may reach (pivot a to a+k).
    # Beyond ~4 pivots apart, two points are rarely the same boundary.
    pattern_pair_reach: int = 4
    # Two-boundary shapes (triangles, wedges, channels, rectangle, broadening).
    pattern_flat_atr: float = 1.0        # a boundary moving under 1 ATR across the shape is flat
    pattern_converge_frac: float = 0.3   # width change beyond 30% = narrowing / widening
    pattern_min_overlap: float = 0.6     # the two boundaries must share 60% of the span
    pattern_min_boundary_touches: int = 5  # pivots on the two lines combined (2+2 is any 4 points)
    # Kept shapes may not overlap each other in time by more than this share of the
    # shorter one -- the fix for three zig-zags stacked on the same six pivots.
    pattern_max_overlap: float = 0.5
    # Cup and handle.
    cup_min_bars: int = 30
    cup_max_bars: int = 150
    cup_max_depth: float = 0.5           # a cup deeper than half the rim is a crash
    cup_round_frac: float = 0.45         # share of bars in the bottom third: a V has 1/3, a U ~0.58
    cup_handle_max: int = 25
    # Sessions since a pattern resolved, after which it is chart history rather than a
    # reason to look. Shapes still FORMING are kept whatever their age -- unresolved
    # means live. Without this every chart carried every pattern in the textbook,
    # "broken" only because price had moved at some point in the last year.
    pattern_max_age: int = 60

    # A break needs volume, per the convention this implements: the article's own rule
    # is a close beyond the boundary on increased volume, and low volume is the
    # signature of a fakeout. 1.5x the 20-day median is the common threshold.
    pattern_volume_mult: float = 1.5
    # A break that closes back inside within this many sessions is reported failed.
    pattern_fakeout_bars: int = 3

    # Flags and pennants: a sharp pole, then a shallow pause.
    pattern_pole_bars: int = 20
    pattern_pole_atr: float = 3.0        # the pole must be a real move
    pattern_flag_bars: int = 12
    pattern_flag_max_range: float = 0.5  # pause must be under half the pole

    # Trendlines.
    trend_min_span: int = 15             # two pivots closer than this are not a trend
    trend_min_touches: int = 2
    trend_max_lines: int = 3             # per side
    # Trendlines projecting further than this from the last close are dropped. Same
    # reasoning as sr_max_dist_atr: a line at 235 under a 635 price is a drawing of
    # last winter, not a level anything is going to touch.
    trend_max_dist_atr: float = 6.0

    # ------------------------------------------------------------- chart scaling
    # Volume pane cap, as a multiple of the median visible bar. Autoscaled, the pane is
    # governed by its largest bar -- and across a sample of eight names the maximum ran
    # 42x to 115x the median, so a typical session rendered under 1% of the pane height
    # and the pane could not answer the one question it exists for.
    #
    # 5x puts the median bar at exactly 1/5 of the pane on every chart and clips ~8% of
    # bars. Measured alternatives are in the comment beside the calculation in
    # history.py. A fixed multiple beats a percentile here because it makes the median
    # line sit at a constant height across tickers; a percentile leaves it wherever
    # that name's particular skew puts it.
    chart_volume_cap_mult: float = 5.0  # retired: the pane no longer clips; kept so old .env files still load
    # A session at this multiple of its own trailing 20-day median volume is a SPIKE:
    # drawn amber in the volume pane and counted under the chart.
    chart_volume_spike_mult: float = 4.0

    # ------------------------------------------------- support / resistance zones
    # Swing-pivot clustering for the ticker chart. See momentum/levels.py for the
    # method and for why every one of these is a judgement rather than a fact.
    #
    # Bars either side of a pivot. 5 finds the turns a swing trader would mark; 2 finds
    # noise, 15 finds only major structure. It also sets the CONFIRMATION LAG -- the
    # last 5 sessions can never hold a confirmed pivot, which is what stops the zones
    # repainting.
    sr_pivot_span: int = 5

    # Sessions searched. ~1 year. Older turns are dropped rather than down-weighted:
    # a level from four years ago is evidence about a different market, and drawing it
    # puts a line on the chart no current participant remembers.
    sr_lookback: int = 250

    # Cluster tolerance, in ATRs. Scales with volatility because "are these two turns
    # at the same level?" means something different for a name that moves 1% a day
    # than for one that moves 6%. Not fitted -- 0.75 ATR is a round number chosen to
    # be a little tighter than a typical day's range.
    sr_cluster_atr: float = 0.75

    # A price touched once is a high, not a level. Two is the minimum that makes
    # "touches" a count of anything.
    sr_min_touches: int = 2

    # Drawn on the chart. Past about six the chart stops being readable and every
    # price is "near a level", which is the same as having no levels at all.
    sr_max_zones: int = 6

    # Zones further than this from the close are dropped. A level 20 ATR away is a true
    # fact about last year and useless on a chart being read to decide something
    # today -- it cannot be reached in any horizon this app addresses, and it crowds
    # out the levels that can. 8 ATR is roughly a quarter's worth of range.
    sr_max_dist_atr: float = 8.0

    # ------------------------------------------------------------------ selection
    rs_lookback: int = 126
    rs_skip: int = 5                    # skip the last week: avoids buying a 1-day spike
    rvol_lookback: int = 126
    rs_pctile_keep: float = 0.80        # keep the top 20% by RS

    # -------------------------------------------------------------------- signals
    atr_period: int = 14
    rsi_period: int = 14
    rsi_fast_period: int = 2
    adx_period: int = 14
    # MACD, on Appel's conventional parameters. Uses standard EMAs, not Wilder --
    # see indicators.ema for why the two smoothers coexist.
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    donchian_long: int = 55
    donchian_short: int = 20
    high52_lookback: int = 252

    donch_atr_clearance: float = 0.25   # break must clear the prior high by 0.25*ATR
    donch_vol_mult: float = 2.0
    # --- squeeze cell (formerly named "vcp"; see momentum/signals/squeeze.py) ---
    # The old VCP_* env names are still accepted so an existing .env that tuned them
    # is not silently ignored -- extra="ignore" would have dropped them without a word.
    squeeze_atr_ratio: float = Field(
        default=0.70,
        validation_alias=AliasChoices("SQUEEZE_ATR_RATIO", "VCP_ATR_RATIO"),
        description="ATR must have contracted to <= this fraction of slope_lookback bars ago",
    )
    squeeze_lookback: int = Field(
        default=20, validation_alias=AliasChoices("SQUEEZE_LOOKBACK", "VCP_LOOKBACK")
    )
    squeeze_vol_mult: float = Field(
        default=1.5, validation_alias=AliasChoices("SQUEEZE_VOL_MULT", "VCP_VOL_MULT")
    )

    # Shared "is this average rising?" lookback, used by the benchmark 200DMA slope
    # test in regime.py and the rising-MA tests in the pullback cell. It was
    # previously vcp_lookback, which made two unrelated modules read as though they
    # depended on the squeeze cell's configuration. Same default (20), so splitting
    # it changes no number.
    slope_lookback: int = 20
    ts_momentum_lookback: int = 90
    ma_fast: int = 20
    ma_mid: int = 100
    ma_slow: int = 200
    pullback_sma_tolerance: float = 0.02
    pullback_rsi_trigger: float = 10.0
    pullback_low_lookback: int = 5

    # ----------------------------------------------------------------------- risk
    atr_stop_mult: float = 2.0
    pullback_atr_stop_mult: float = 1.5
    chandelier_atr_mult: float = 3.0
    extension_atr_mult: float = 4.0     # > 4 ATR above SMA20 = extended, docks conviction

    max_position_pct: float = 0.12
    sector_cap: float = 0.25
    portfolio_heat_cap: float = 0.06

    # ----------------------------------------------------------------- conviction
    conv_w_signals: float = 2.0
    conv_w_rs: float = 3.0
    conv_w_near52w: float = 1.5
    conv_w_pead: float = 1.0            # inert: no earnings feed exists (see below)
    conv_w_extended: float = 1.0
    conv_near52w_threshold: float = 0.03

    # TODO(earnings): no earnings/results feed exists in this DB. corp_action_event
    # carries AGM/EGM, which are MEETING dates, not results dates -- using them as an
    # earnings proxy would be fabrication. `earnings` is served as null and pead_flag
    # is always 0. Point earnings_table at a real feed to activate both.
    earnings_table: str | None = None

    # ------------------------------------------------------ bulk and block deals
    # Read from the deals pipeline's Supabase (nse-surveillance-pipeline, tables
    # bulk_deals / block_deals) over its REST API with the ANON key,
    # which is read-only under that project's RLS. Unset = the deals features switch
    # off and say so; nothing else depends on them.
    deals_supabase_url: str | None = None
    deals_supabase_key: str | None = None
    deals_chart_days: int = 800        # history marked on a ticker's chart
    deals_recent_days: int = 10        # what counts as "recent" on the shortlist
    deals_cache_seconds: int = 600

    # ------------------------------------------------------- style factor exposures
    # momentum/factors.py. Fundamentals come from the screener pipeline's Supabase
    # (nse-announcements, view v_screener_joined, refreshed daily) over REST with the
    # publishable key, read-only. Unset = the fundamental factors are NULL and say
    # why; the price factors still compute. The key is the project's PUBLISHABLE
    # key, which Supabase designs to ship in public clients, so it is a default here
    # rather than one more GitHub variable that could silently be missing.
    screener_supabase_url: str | None = "https://wbsknoqsxgyasirbbpju.supabase.co"
    screener_supabase_key: str | None = "sb_publishable_m7M9-o3GmzcB7O8sZHlZDQ_Fez4yjji"
    # The cap-weighted market the betas and idiosyncratic returns are measured
    # against. NIFTY 500 rather than the scan's NIFTY 50: the estimation universe is
    # ~2,800 names, and a 50-stock market makes every small cap look high-residual.
    factor_market_index: str = "NIFTY 500"
    factor_beta_window: int = 252          # sessions; Barra/MAC3 use one year
    factor_beta_halflife: int = 63         # exponential weights, a quarter
    factor_min_obs: int = 126              # fewer returns than this -> no beta
    factor_liquidity_window: int = 63
    # An industry with fewer estimation-universe members than this is too thin to be
    # a peer group; the broad sector is used instead.
    factor_min_peers: int = 8
    factor_winsor: float = 3.0
    factor_history_sessions: int = 260     # rows kept in momentum.factor_exposure

    # ------------------------------------------------------------------ options
    # momentum/options.py. The rate is the financing leg of Black-76 (discounting and
    # the parity forward), and nothing more precise than "roughly the call rate" is
    # warranted: a 1% error in r moves a one-month IV by hundredths of a vol point.
    options_rate: float = 0.065
    options_history_sessions: int = 520    # two years of daily summaries (the IV percentile)
    options_strike_sessions: int = 5       # strike-level rows kept (yesterday's OI, hedge pricing)
    # The intraday refresh quotes only strikes within this band of spot; the EOD sweep
    # takes every strike. +/-15% covers the 25-delta wings of any one-month stock option
    # under ~60 vol, and cuts the sweep from ~30k keys to ~12k.
    options_intraday_band: float = 0.15

    # ---------------------------------------------------------------- GDELT news
    # momentum/news.py. GDELT's GKG 2.1 is published every 15 minutes; the hourly job
    # processes every slot since the last one stored, looking back at most this far
    # (a longer hole is a backfill: `cli.py news-ingest --days N`).
    news_gkg_base: str = "https://data.gdeltproject.org/gdeltv2"
    news_lookback_hours: int = 12
    # Slots younger than this that 404 are retried next run, not marked missing --
    # GDELT lists a file in lastupdate.txt a few minutes before it can be fetched.
    news_missing_after_minutes: int = 60
    news_retention_days: int = 400
    # Story-level sentiment from GDELT document tone. An article is POSITIVE when its
    # tone is at least news_pos_tone, NEGATIVE at or below news_neg_tone, neutral in
    # between. Cut-offs calibrated on the matched Indian-equity corpus (see
    # `cli.py news-calibrate`) so that roughly a fifth of stories fall in each tail
    # and most are neutral, the way Bloomberg's story classifier reads.
    # 2026-10-24, 31,432 matched articles over 30 days: median +0.92 (Indian business
    # news reads mildly positive), p20 -1.13, p80 +2.96. Cut-offs at p80 / p20.
    news_pos_tone: float = 3.0
    news_neg_tone: float = -1.1
    news_baseline_days: int = 30           # "normal" article count for the heat ratio

    # ------------------------------------------------------------- Kite live quotes
    # Zerodha Kite Connect. The access token is valid for one trading day and needs a
    # browser login each morning; the tracker READS the token the Strategy_3 live
    # harness already caches (kite_session.py), so one login a day serves both. The
    # token can also be pasted into the tracker's own Live panel.
    kite_api_key: str | None = None
    kite_api_secret: str | None = None
    kite_token_file: str | None = None  # JSON with {"access_token": ...}
    kite_poll_seconds: int = 5

    # ------------------------------------------------------ Kite market data
    # momentum/kite_data.py -- the tracker's own EOD panel (mkt schema), replacing the
    # nse_eod_pipeline dependency.
    # 2019 since 2026-10-23 (was 2023, matching the old gold panel): the factor model's
    # long-term reversal needs five years plus one of closes. Existing series were
    # extended with `kite-backfill`, not --full, which would reset past series facts.
    kite_history_start: dt.date = dt.date(2019, 1, 1)
    # Indices go further back: three series, a few calls, and the VIX percentile and
    # regime tests want years of context rather than the equity panel's depth.
    kite_index_history_start: dt.date = dt.date(2015, 1, 1)
    kite_hist_rps: float = 2.8           # Kite allows 3 historical calls a second
    kite_overlap_days: int = 10          # sessions re-fetched to detect re-adjustment
    kite_adjust_tol: float = 0.005       # close drift that means Kite re-adjusted
    adv_window: int = 20                 # adv_20 = mean turnover over this many sessions
    kite_gap_limit: float = 0.40         # a close-to-close move beyond this = held for review
    kite_gap_lookback: int = 400         # sessions checked (covers the longest RS lookback)

    @property
    def risk_budget_full(self) -> float:
        """Rupee risk per trade before the regime multiplier."""
        return self.book_value * self.risk_pct


_settings: Settings | None = None


def build_info() -> dict[str, str | None]:
    """Which commit this process is actually running.

    WHY THIS EXISTS
    ---------------
    "Is the new version live?" was unanswerable from outside the app. Everything
    except /api/ping sits behind the login gate, /api/ping deliberately reveals
    nothing, and the login page is server-rendered so it never names the frontend
    bundle. The only way to tell which build was serving was to log in and look for a
    feature -- which fails in the one case that matters, where a stale cached
    index.html means two people looking at the same URL see different builds and
    neither has any way to say so.

    So the commit is reported in /api/health and printed in the footer. Two people can
    then compare a seven-character string instead of arguing about whether a panel is
    missing.

    Render injects RENDER_GIT_COMMIT and RENDER_GIT_BRANCH into every service it
    builds from a repo, so nothing has to be baked in at image build time. Locally
    both are unset and the values are None, which reads as "not a Render deploy"
    rather than as an error.
    """
    commit = os.environ.get("RENDER_GIT_COMMIT") or None
    return {
        "commit": commit[:7] if commit else None,
        "commit_full": commit,
        "branch": os.environ.get("RENDER_GIT_BRANCH") or None,
        "service": os.environ.get("RENDER_SERVICE_NAME") or None,
    }


def get_settings(reload: bool = False) -> Settings:
    global _settings
    if _settings is None or reload:
        _settings = Settings()
    return _settings

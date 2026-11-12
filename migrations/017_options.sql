-- Options analytics per F&O underlying: implied vol, expected move, skew, OI
-- positioning and the OI build-up read. Live from Kite, stored once a session (and
-- refreshed intraday) by `momentum options`. See momentum/options.py.
--
-- WHAT A ROW MEANS
-- One underlying (a stock or an index) on one session, summarised over its near and
-- next expiry. An intraday refresh REPLACES the same date's row, so the latest row for
-- a name is "the chain as last seen", and `as_of` says when that was.
--
-- UNITS
-- Open interest is in UNITS (shares / index units), as Kite and NSE's bhavcopy both
-- report it -- divide by `lot` for contracts. Vols are annualised fractions (0.25 =
-- 25%). Moves and changes are fractions of price. Strikes are rupees.
--
-- WHY THE SUMMARY IS WIDE AND THE STRIKES ARE PRUNED
-- ~225 names a session, so two years of summaries is ~110k rows of float4 -- cheap,
-- and it is what the IV percentile is computed from. The strike detail is ~30k rows a
-- session and only needed for yesterday's OI (the change) and the hedge pricing, so
-- only the last few sessions are kept.

CREATE TABLE IF NOT EXISTS momentum.option_daily (
    trade_date          date    NOT NULL,
    name                text    NOT NULL,       -- Kite NFO `name` = NSE symbol
    isin                text,                   -- from mkt.instrument; NULL for an index
    kind                text    NOT NULL,       -- 'stock' | 'index'
    lot                 integer,
    spot                real,
    spot_chg_pct        real,
    fut_near_expiry     date,
    fut_near_px         real,
    fut_basis_ann       real,
    fut_oi_near         bigint,
    fut_oi_total        bigint,                 -- across every listed expiry: survives roll week
    fut_oi_prev_total   bigint,
    fut_oi_chg_pct      real,
    fut_px_chg_pct      real,
    buildup             text,                   -- long_buildup | short_buildup | long_unwinding | short_covering | flat
    near_expiry         date,
    near_dte            integer,
    near_forward        real,
    near_forward_source text,                   -- future | parity | spot
    near_atm_strike     real,
    near_atm_iv         real,
    near_iv_call        real,
    near_iv_put         real,
    near_iv_gap         real,                   -- |call IV - put IV| at the money: the parity check
    near_iv_quality     text,                   -- ok | thin (see options.py IV_GAP_MAX)
    near_straddle       real,
    near_straddle_pct   real,
    near_move_pct       real,                   -- one sigma to expiry, fraction of forward
    near_move_1d_pct    real,                   -- one-day sigma
    near_rr25           real,                   -- IV(25d put) - IV(25d call)
    near_pcr_oi         real,
    near_pcr_vol        real,
    near_max_pain       real,
    near_call_wall      real,
    near_put_wall       real,
    near_call_oi        bigint,
    near_put_oi         bigint,
    near_call_oi_chg    bigint,
    near_put_oi_chg     bigint,
    near_n_iv           integer,
    next_expiry         date,
    next_dte            integer,
    next_atm_iv         real,
    next_iv_quality     text,
    next_rr25           real,
    next_pcr_oi         real,
    next_max_pain       real,
    next_move_pct       real,
    next_call_wall      real,
    next_put_wall       real,
    iv_slope            real,                   -- next - near ATM IV
    base_iv             real,                   -- flat vol once the event is removed
    event_move_pct      real,                   -- sqrt of the jump variance
    event_share         real,                   -- the jump's share of that expiry's variance
    event_window        text,                   -- near | next
    event_flag          boolean,
    iv_pctile           real,                   -- vs this name's stored history (>= 20 sessions)
    iv_rank             real,
    iv_hist_n           integer,
    quoted              integer,
    requested           integer,
    as_of               timestamptz,
    PRIMARY KEY (trade_date, name)
);
CREATE INDEX IF NOT EXISTS option_daily_name_ix ON momentum.option_daily (name, trade_date DESC);

CREATE TABLE IF NOT EXISTS momentum.option_strike (
    trade_date  date    NOT NULL,
    name        text    NOT NULL,
    expiry      date    NOT NULL,
    strike      real    NOT NULL,
    ce_px       real,
    ce_oi       bigint,
    ce_vol      bigint,
    ce_iv       real,
    ce_delta    real,
    pe_px       real,
    pe_oi       bigint,
    pe_vol      bigint,
    pe_iv       real,
    pe_delta    real,
    PRIMARY KEY (trade_date, name, expiry, strike)
);

CREATE TABLE IF NOT EXISTS momentum.option_run (
    trade_date   date        PRIMARY KEY,
    computed_at  timestamptz NOT NULL DEFAULT now(),
    names        integer,
    quoted       integer,
    requested    integer,
    fetch_ms     integer,
    intraday     boolean,
    detail       jsonb
);

ALTER TABLE momentum.option_daily ENABLE ROW LEVEL SECURITY;
ALTER TABLE momentum.option_strike ENABLE ROW LEVEL SECURITY;
ALTER TABLE momentum.option_run ENABLE ROW LEVEL SECURITY;

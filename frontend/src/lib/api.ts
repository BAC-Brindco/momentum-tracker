// The single place that talks to the backend. Types mirror the API contract exactly;
// nothing is computed here. Indicators live in the backend so the chart and the
// shortlist can never disagree about a number.

export interface Regime {
  state: 'risk_on' | 'neutral' | 'risk_off' | 'unknown'
  risk_multiplier: number
  benchmark: string
  index_close?: number | null
  index_sma200?: number | null
  index_vs_200dma: number | null
  index_rising: boolean | null
  breadth_pct: number | null
  vix: number | null
  vix_pctile: number | null
  vix_status: string
  // Which percentile band the reading sits in, classified by the BACKEND. The card's
  // colour comes from this, never from a threshold re-derived here -- `extreme` is
  // the same vix_extreme_pctile that gates risk_on off, so a locally invented cut-off
  // could colour the card differently from the rule that moved position sizes.
  // null means no reading, which is not the same as 'normal'.
  vix_verdict: 'extreme' | 'elevated' | 'normal' | null
  vix_bands: { elevated: number; extreme: number }
  as_of: string | null
  scan_available: boolean
  config_hash?: string
  reason: string
  // --- policy transparency: how the call was reached ---
  policy: 'min' | 'blend' | 'veto'
  policy_options: string[]
  trend_verdict: 'risk_on' | 'neutral' | 'risk_off' | null
  breadth_verdict: 'risk_on' | 'neutral' | 'risk_off' | null
  mixed: boolean
  // --- what the benchmark actually is ---
  benchmark_is_proxy: boolean
  benchmark_caveat: string | null
}

export interface Spark {
  closes: number[]
  change_pct: number | null
  first: number
  last: number
  from: string
  to: string
  sessions: number
}

export interface Candidate {
  rank: number
  isin: string
  symbol: string
  series_flag: string | null
  quality_status: string
  sector: string | null
  sector_rank: number | null
  sector_median_rs: number | null
  close: number
  rs_score: number | null
  rs_pctile: number | null
  dist_52w_high: number | null
  atr14: number | null
  adv_20: number | null
  extension_atr: number | null
  vol_vs_median: number | null
  signals: string[]
  signal_labels: string[]
  timing_signals: string[]
  trader_sheet: boolean
  is_sme: boolean
  entry_ref: number | null
  stop: number | null
  one_r: number | null
  shares: number | null
  position_value: number | null
  pct_book: number | null
  risk_amount: number | null
  conviction: number | null
  breach_flags: string[]
  // Bulk/block deals in the last deals_recent_days, newest first.
  deals?: Deal[]
  // Corporate actions announced to go ex in the next three weeks.
  corp_upcoming?: Array<{ ex_date: string; type: string; label: string }>
  as_of: string
  // Newness versus the PREVIOUS scan (not yesterday's calendar date -- over a
  // weekend that is three days back). null when there is no prior scan to
  // compare against, which is different from "not new".
  // Raw closes; the SVG normalises per row. Null when the window has <2 sessions.
  spark: Spark | null
  is_new: boolean | null
  days_on_list: number | null
  first_seen: string | null
  rank_change: number | null
}

export interface RiskFooter {
  prospective_heat_pct: number
  heat_cap_pct: number
  heat_breaches_cap: boolean
  candidate_count: number
  max_sector: string | null
  max_sector_pct_book: number
  sector_cap_pct: number
  note: string
}

export interface ScanResponse {
  as_of: string | null
  scan_available: boolean
  stale?: boolean
  config_hash?: string
  regime_state?: string
  risk_multiplier?: number
  counts: {
    universe_rows: number
    gated_rows: number
    strong_rs_rows: number
    candidate_rows: number
  } | null
  risk: RiskFooter | null
  candidates: Candidate[]
  notes?: string | null
  hint?: string
}

export interface SignalDetail {
  name: string
  label: string
  timing: boolean
  fired: boolean
  entry_ref: number | null
  stop: number | null
  one_r: number | null
  meta: Record<string, unknown>
}

export interface Snapshot {
  isin: string
  symbol: string
  name: string | null
  as_of: string
  verified: boolean
  quality_status: string
  sector: string | null
  sector_rank: number | null
  in_scan: boolean
  rank: number | null
  rs_score: number | null
  rs_pctile: number | null
  ret_126d_skip5: number | null
  realized_vol_126d: number | null
  close: number | null
  high52: number | null
  dist_52w_high: number | null
  atr: number | null
  atr_pct_of_price: number | null
  adv: number | null
  extension_atr: number | null
  vol_vs_median: number | null
  rsi14: number | null
  rsi2: number | null
  adx14: number | null
  sma20: number | null
  sma100: number | null
  sma200: number | null
  chandelier: number | null
  regime: Partial<Regime> & { state?: string; risk_multiplier?: number; note?: string }
  sizing: {
    shares: number
    one_r: number | null
    entry_ref: number | null
    stop: number | null
    position_value: number
    pct_book: number
    risk_amount: number
    breach_flags: string[]
    hypothetical: boolean
  }
  conviction: {
    score: number
    components: Record<string, number>
    flags: Record<string, boolean>
  }
  signals: string[]
  timing_signals: string[]
  trader_sheet: boolean
  signals_detail: SignalDetail[]
  earnings: null | unknown
  /** Style factor exposures; null outside the gated universe or before the job runs. */
  factors?: FactorBlock | null
  /** Latest stored options summary; null when the name has no listed options. */
  options?: OptionDailyRow | null
  stop_vs_move?: StopVsMove | null
}

// ------------------------------------------------------------------ options
// momentum/options.py. Vols are annualised fractions, moves and changes are fractions
// of price, OI is in UNITS (divide by `lot` for contracts), strikes are rupees.

export interface OptionLeg {
  px: number | null          // the price IV was solved from (book mid, or today's last)
  fresh: boolean             // a live book or a trade today; a stale print gets no IV
  ltp: number | null
  bid: number | null
  ask: number | null
  oi: number | null
  oi_chg: number | null      // vs the last stored session; null before the first
  volume: number | null
  prev_close: number | null
  iv: number | null
  delta: number | null
  quoted: boolean
}

export interface OptionStrikeRow { strike: number; ce: OptionLeg; pe: OptionLeg }

export interface OptionExpiry {
  expiry: string
  dte: number
  T: number
  forward: number | null
  forward_source: 'future' | 'parity' | 'spot' | null
  atm_strike: number | null
  atm_iv: number | null
  iv_call_atm: number | null
  iv_put_atm: number | null
  iv_gap: number | null
  iv_quality: 'ok' | 'thin'
  straddle: number | null
  straddle_pct: number | null
  move_pct: number | null
  move_1d_pct: number | null
  iv_call_25d: number | null
  iv_put_25d: number | null
  rr25: number | null
  pcr_oi: number | null
  pcr_vol: number | null
  max_pain: number | null
  call_wall: number | null
  put_wall: number | null
  call_oi: number
  put_oi: number
  call_oi_chg: number | null
  put_oi_chg: number | null
  n_strikes: number
  n_quoted: number
  n_iv: number
  n_fresh: number
  strikes: OptionStrikeRow[]
}

export interface OptionTerm {
  iv_near: number | null
  iv_next: number | null
  slope: number | null
  base_iv: number | null
  event_move_pct: number | null
  event_share: number | null
  event_window: 'near' | 'next' | null
  event_flag: boolean
  sound: boolean
}

export type Buildup = 'long_buildup' | 'short_buildup' | 'long_unwinding' | 'short_covering' | 'flat'

export interface OptionFuture {
  tradingsymbol: string
  expiry: string
  days: number
  ltp: number | null
  prev_close: number | null
  oi: number | null
  oi_contracts: number | null
  volume: number | null
  basis_ann: number | null
}

export interface OptionChain {
  name: string
  kind: 'stock' | 'index'
  lot: number | null
  spot: { ltp: number | null; prev_close: number | null; chg_pct: number | null; quoted: boolean }
  futures: OptionFuture[]
  fut_oi_total: number | null
  fut_oi_prev_total: number | null
  fut_oi_chg_pct: number | null
  fut_px_chg_pct: number | null
  buildup: Buildup | null
  expiries: OptionExpiry[]
  term: OptionTerm
  as_of: string
  market: string
  quoted: number
  requested: number
  fetch_ms: number
  prev_session: string | null
  stored: OptionDailyRow | null
  history: {
    dates: string[]
    atm_iv: Array<number | null>
    pcr_oi: Array<number | null>
    fut_oi: Array<number | null>
    rr25: Array<number | null>
    spot: Array<number | null>
    max_pain: Array<number | null>
  } | null
  store_error: string | null
  labels: Record<Buildup, string>
}

/** One stored row of momentum.option_daily, as the board and the Snapshot read it. */
export interface OptionDailyRow {
  trade_date: string
  name: string
  isin: string | null
  kind: 'stock' | 'index'
  lot: number | null
  spot: number | null
  spot_chg_pct: number | null
  fut_near_expiry: string | null
  fut_near_px: number | null
  fut_basis_ann: number | null
  fut_oi_near: number | null
  fut_oi_total: number | null
  fut_oi_prev_total: number | null
  fut_oi_chg_pct: number | null
  fut_px_chg_pct: number | null
  buildup: Buildup | null
  buildup_label?: string | null
  near_expiry: string | null
  near_dte: number | null
  near_forward: number | null
  near_forward_source: string | null
  near_atm_strike: number | null
  near_atm_iv: number | null
  near_iv_call: number | null
  near_iv_put: number | null
  near_iv_gap: number | null
  near_iv_quality: 'ok' | 'thin' | null
  near_straddle: number | null
  near_straddle_pct: number | null
  near_move_pct: number | null
  near_move_1d_pct: number | null
  near_rr25: number | null
  near_pcr_oi: number | null
  near_pcr_vol: number | null
  near_max_pain: number | null
  near_call_wall: number | null
  near_put_wall: number | null
  near_call_oi: number | null
  near_put_oi: number | null
  near_call_oi_chg: number | null
  near_put_oi_chg: number | null
  near_n_iv: number | null
  next_expiry: string | null
  next_dte: number | null
  next_atm_iv: number | null
  next_iv_quality: 'ok' | 'thin' | null
  next_rr25: number | null
  next_pcr_oi: number | null
  next_max_pain: number | null
  next_move_pct: number | null
  next_call_wall: number | null
  next_put_wall: number | null
  iv_slope: number | null
  base_iv: number | null
  event_move_pct: number | null
  event_share: number | null
  event_window: 'near' | 'next' | null
  event_flag: boolean | null
  iv_pctile: number | null
  iv_rank: number | null
  iv_hist_n: number | null
  quoted: number | null
  requested: number | null
  as_of: string | null
  shortlist_rank?: number | null
}

export interface OptionSession {
  time: string
  atm_iv: number | null
  iv_pctile: number | null
  iv_quality: 'ok' | 'thin' | null
  move_1d_pct: number | null
  move_pct: number | null
  fut_oi: number | null
  fut_oi_contracts: number | null
  fut_oi_chg_pct: number | null
  fut_px_chg_pct: number | null
  buildup: Buildup | null
  put_wall: number | null
  call_wall: number | null
  max_pain: number | null
  pcr_oi: number | null
  rr25: number | null
  event_flag: boolean
  event_move_pct: number | null
  event_window: 'near' | 'next' | null
  near_expiry: string | null
}

export interface StrikeProfileRow {
  strike: number
  call_oi: number
  put_oi: number
  call_chg: number | null
  put_chg: number | null
  net_oi: number
  gamma_density: number | null
}

export interface StrikeProfile {
  expiry: string
  trade_date: string
  prev_date: string | null
  spot: number
  forward: number
  lot: number | null
  max_pain: number | null
  call_wall: number | null
  put_wall: number | null
  gamma_peak: number | null
  gamma_lean_above: number | null
  total_density: number | null
  strikes: StrikeProfileRow[]
}

export interface OptionsChart {
  available: boolean
  as_of?: string
  sessions: OptionSession[]
  cone: {
    from: string
    expiry: string
    move_pct: number
    anchor: number
    hi: LinePoint[]
    lo: LinePoint[]
    which: 'near' | 'next'
  } | null
  events: Array<{ time: string; move_pct: number | null; window: 'near' | 'next' | null; expiry: string | null }>
  profile: StrikeProfile | null
  latest: OptionDailyRow | null
  labels?: Record<Buildup, string>
}

export interface StopVsMove {
  stop_pct: number
  move_1d_pct: number | null
  move_expiry_pct: number | null
  stop_in_daily_sigmas: number | null
  stop_in_expiry_sigmas: number | null
  inside_daily_noise: boolean | null
  inside_expiry_move: boolean | null
}

export interface OptionsBoard {
  available: boolean
  reason?: string
  as_of: string | null
  scan_date?: string | null
  rows: OptionDailyRow[]
  indices: OptionDailyRow[]
  summary: {
    names: number
    indices: number
    buildup_counts: Record<Buildup, number>
    event_flags: number
    with_pctile: number
    median_stock_iv: number | null
    shortlist_covered: number
    shortlist_size: number
    intraday: boolean | null
    computed_at: string | null
  } | null
  labels?: Record<Buildup, string>
  event_flag_at?: { stock: number; index: number }
}

export interface HedgeLeg {
  strike: number
  premium: number
  iv: number | null
  delta: number | null
  lots: number
  cost: number
  cost_pct_book: number | null
  cost_ann_pct_book: number | null
  protects_below_pct: number | null
}

export interface OptionsHedge {
  available: boolean
  reason?: string
  index?: string
  as_of?: string
  scan_date?: string
  expiry?: string | null
  dte?: number | null
  spot?: number
  lot?: number
  book_value?: number
  beta_notional?: number
  book_beta?: number | null
  names?: number
  with_beta?: number
  lots_exact?: number
  atm_put?: HedgeLeg | null
  otm_put?: HedgeLeg | null
  index_iv?: number | null
}

export interface FactorExposure {
  key: string
  label: string
  group: 'style' | 'fundamental' | 'idio'
  definition: string
  /** z-score vs the cap-weighted estimation universe; null = not computable */
  exposure: number | null
  /** cap-weighted mean exposure of the peer group (excluding this name) */
  peer_mean: number | null
  active: number | null
  /** share of peers with a lower exposure, 0..1 */
  peer_pctile: number | null
  peer_n: number
  /** Bloomberg's Exposure History box: three months of this exposure; null under 5 sessions */
  range_3m?: { min: number; median: number; max: number; n: number } | null
}

export interface FactorBlock {
  as_of: string
  peer_group: string | null
  peer_count: number
  mcap_cr: number | null
  market: string
  fundamentals_as_of: string | null
  factors: FactorExposure[]
  /** Bloomberg TLTS views, factor keys in the terminal's order */
  views?: { summary: string[]; mac3: string[] }
  raw: Record<string, number | null> | null
  history: { dates: string[]; series: Record<string, (number | null)[]> }
}

export interface FactorMeta {
  key: string
  label: string
  group: 'style' | 'fundamental' | 'idio'
  definition: string
  /** raw descriptor that orders this factor past the ±3σ clip; null = rank by σ */
  raw_key: string | null
}

/** The Factors screen. Columnar: one array per field, index i is one security. */
export interface FactorUniverse {
  as_of: string | null
  available: boolean
  market?: string
  fundamentals_as_of?: string | null
  factors: FactorMeta[]
  n: number
  isin?: string[]
  symbol?: string[]
  sector?: (string | null)[]
  peer_group?: (string | null)[]
  mcap_cr?: (number | null)[]
  shortlist_rank?: (number | null)[]
  z?: Record<string, (number | null)[]>
  raw?: Record<string, (number | null)[]>
}

export interface FactorTilt {
  as_of: string | null
  available: boolean
  factors: FactorMeta[]
  names?: number
  today: Record<string, number | null> | null
  history: { dates: string[]; series: Record<string, (number | null)[]> }
}

export interface LinePoint { time: string; value: number }
// GDELT news (momentum/news.py). Counts are articles naming the company; a story is
// positive / negative by its GDELT document tone against the thresholds.
export interface NewsStatus { available: boolean; last_slot: string | null; errors_24h: number }
export interface NewsHeadline {
  seen_at: string
  source: string
  title: string
  url: string
  tone: number | null
  label: -1 | 0 | 1
  mentions: number
  in_title: boolean
}
export interface NewsBlock {
  available: boolean
  isin: string
  status: NewsStatus
  thresholds: { pos: number; neg: number }
  bin_minutes?: number
  bins?: { t: number[]; n: number[]; pos: number[]; neg: number[] }
  daily?: { d: string[]; n: number[]; pos: number[]; neg: number[]; sentiment: Array<number | null> }
  summary?: {
    today: number
    today_pos: number
    today_neg: number
    sentiment_today: number | null
    last_7d: number
    sentiment_7d: number | null
    baseline_daily: number
    heat: number | null
  }
  headlines?: NewsHeadline[]
}
export interface NewsBoardRow {
  isin: string
  symbol: string
  rank: number
  n_24h: number
  n_7d: number
  baseline_daily: number
  heat: number | null
  pos_24h: number
  neg_24h: number
  pos_7d: number
  neg_7d: number
  sentiment_7d: number | null
  last_title: string | null
  last_url: string | null
  last_seen: string | null
}
export interface NewsBoard { available: boolean; status: NewsStatus; as_of: string | null; rows: NewsBoardRow[] }

export interface Bar { time: string; open: number; high: number; low: number; close: number }
export interface VolumePoint {
  time: string
  // The TRUE session volume (adjusted shares). Never capped: the pane compresses the
  // scale for drawing, the tooltip prints this.
  value: number
  color: string
  dir: 'up' | 'down'
  // At chart_volume_spike_mult x its own trailing 20-day median or more.
  spike: boolean
  ratio: number | null      // volume / trailing 20-day median
  chg_pct: number | null    // close vs previous close, %
  deliv_pct: number | null
  turnover: number | null   // rupees
  // true = NSE's traded value (pipeline); false = typical price x volume (estimate)
  turnover_is_nse?: boolean
}

// One exchange corporate action (NSE pipeline feed), past or announced.
export interface CorpAction {
  ex_date: string
  record_date: string | null
  type: string
  label: string
  purpose: string | null
  div_amount: number | null
  ratio: string | null
  price_event: boolean
  upcoming: boolean
}

// One bulk or block deal row, from the deals pipeline.
export interface Deal {
  date: string
  symbol: string
  kind: 'bulk' | 'block'
  side: 'buy' | 'sell'
  client: string
  quantity: number | null
  price: number | null
  value_cr: number | null
}

// One chart session with deals on it.
export interface DealDay {
  date: string
  kinds: Array<'bulk' | 'block'>
  side: 'buy' | 'sell' | 'both'
  buy_qty: number
  sell_qty: number
  buy_cr: number
  sell_cr: number
  net_qty: number
  rows: number
}

export interface Deals {
  available: boolean
  reason: string | null
  deals: Deal[]
  days: DealDay[]
}

export interface LiveQuote {
  ltp: number | null
  open: number | null
  high: number | null
  low: number | null
  prev_close: number | null
  change: number | null
  change_pct: number | null
  volume: number | null
  last_trade_time: string | null
}

export interface LiveQuotes {
  as_of: string
  market: 'pre' | 'open' | 'closed'
  quotes: Record<string, LiveQuote>
  missing: string[]
}

export interface LiveStatus {
  configured: boolean
  has_secret: boolean
  token: boolean
  token_source: string | null
  market: 'pre' | 'open' | 'closed'
  poll_seconds: number
  login_url: string | null
  user: string | null
  error: string | null
}
export interface PriceLine {
  price: number
  title: string
  color: string
  lineStyle: number
  // Marks a support/resistance line, so the `sr` toggle can hide just those without
  // the frontend having to recognise them by title or colour.
  sr?: boolean
  // Which zone it is, matching SRZone.id, so zones can be shown one at a time.
  srId?: number
}

// One support/resistance zone. See momentum/levels.py: swing pivots confirmed by N
// bars each side, clustered within a fraction of ATR, ranked by touches discounted
// for age. Reproducible, traceable to dated bars — and unbacktested.
export interface SRZone {
  // Stable, assigned in drawing order (top of the chart down), so a table row and the
  // line it explains always refer to the same zone.
  id: number
  kind: 'support' | 'resistance'
  lo: number
  hi: number
  mid: number
  width_pct: number | null
  touches: number
  from_highs: number
  from_lows: number
  // Former resistance price has since cleared (or support it has lost). A factual
  // observation about which side of those turning points price now sits — not a
  // claim that the level will hold.
  flipped: boolean
  first_touch: string
  last_touch: string
  sessions_since_touch: number
  dist_pct: number
  dist_atr: number
  score: number
  pivots: Array<{ date: string; price: number; kind: 'high' | 'low' }>
}

export interface SRLevels {
  available: boolean
  reason?: string | null
  zones: SRZone[]
  close?: number
  atr?: number
  tolerance?: number
  pivots_found?: number
  clusters_found?: number
  dropped_too_far?: number
  resistance_count?: number
  support_count?: number
  lookback_sessions?: number
  // Why nothing is ever marked at this week's high: a pivot is only confirmed this
  // many sessions after it forms.
  confirmation_lag_sessions?: number
  params?: Record<string, number>
  notes?: Record<string, string>
}
export interface Marker {
  time: string
  position: 'aboveBar' | 'belowBar' | 'inBar'
  shape: 'arrowUp' | 'arrowDown' | 'circle' | 'square'
  color: string
  text: string
}

// ---------------------------------------------------------- trendlines & patterns
export interface ShapePoint { time: string; value: number }

export interface Trendline {
  id: number
  kind: 'support' | 'resistance'
  touches: number
  from: string
  to: string
  span_sessions: number
  slope_pct_per_bar: number
  direction: 'rising' | 'falling' | 'flat'
  // Two points: a straight line is defined by its endpoints, and sending a value per
  // bar would be inventing data to describe it.
  points: ShapePoint[]
  value_now: number
  dist_pct: number | null
  pivots: Array<{ date: string; price: number }>
  broken: boolean
}

// confirmed   broke the way the shape implies
// invalidated broke the other way, so the shape was wrong
// failed      broke correctly, then closed straight back inside (the fakeout)
// forming     not yet resolved
export type PatternState = 'confirmed' | 'invalidated' | 'failed' | 'forming'

export interface ChartPattern {
  id: number
  name: string
  label: string
  bias: 'bullish' | 'bearish' | 'neutral'
  from: string
  to: string
  points: ShapePoint[]
  upper?: ShapePoint[]
  lower?: ShapePoint[]
  neckline?: number | null
  height?: number
  // The textbook measured move. Reported because it is the convention and because it
  // is checkable — NOT because price is expected to reach it.
  target?: number | null
  target_basis?: string
  state: PatternState
  direction: 'up' | 'down' | null
  bars_since_break: number | null
  age_sessions?: number
  volume_ratio: number | null
  volume_confirms: boolean | null
  closed_back_inside: boolean
  touches?: number
}

export interface Shapes {
  available: boolean
  reason?: string | null
  trendlines: Trendline[]
  patterns: ChartPattern[]
  tolerance?: number
  lookback_sessions?: number
  found?: number
  aged_out?: number
  suppressed?: number
  params?: Record<string, number>
  notes?: Record<string, string>
}

export interface History {
  isin: string
  symbol: string | null
  from: string | null
  to: string | null
  bars: Bar[]
  volume: VolumePoint[]
  overlays: Record<string, LinePoint[]>
  panes: {
    // 20-session rolling median of volume, drawn over the histogram. The same
    // vol_med20 that feeds vol_vs_median on the shortlist, so the line and the column
    // cannot disagree.
    volume_med: LinePoint[]
    rsi14: LinePoint[]
    adx14: LinePoint[]
    macd: LinePoint[]
    macd_signal: LinePoint[]
    macd_hist: Array<{ time: string; value: number; color: string }>
    // Options panes. iv / rv20 in vol points (25 = 25%); fut_oi_chg in percent,
    // coloured by the session's build-up quadrant.
    iv?: LinePoint[]
    rv20?: LinePoint[]
    fut_oi_chg?: Array<{ time: string; value: number; color: string }>
  }
  // Declared by the BACKEND so a new indicator shows up in the toggle list without a
  // frontend change, and so the two cannot disagree about which pane it belongs to.
  series: Array<{
    key: string
    label: string
    group: 'overlay' | 'pane'
    default: boolean
  }>
  priceLines: PriceLine[]
  levels?: SRLevels
  shapes?: Shapes
  markers: Marker[]
  deals?: Deals
  /** Option-chain context for the window: see momentum/options.py chart_block. */
  options?: OptionsChart
  corporate_actions?: { available: boolean; events: CorpAction[] }
  colors: Record<string, string>
  meta: {
    pricescale: number
    minMove: number
    verified: boolean
    adjusted: boolean
    timezone: string
    // Volume pane. Nothing is capped: see momentum/history.py.
    volume_median: number | null
    volume_max: number | null
    volume_spikes: number
    volume_spike_mult: number
    deliv_pct_20d?: number | null
    rsi_guides: number[]
    adx_guides: number[]
    signals_fired: string[]
    timing_fired: string[]
    macd_params: number[]
  }
}

export interface SectorFlowRow {
  rank: number
  sector: string
  net_inr_cr: number | null
  net_prior_inr_cr: number | null
  direction: 'improving' | 'deteriorating' | 'flat' | null
  nsdl_sectors: number
}

export interface SectorHistory {
  available: boolean
  sector: string
  components: string[]
  points: Array<{ time: string; value: number; label: string }>
  cadence?: string
  stats: {
    periods: number
    net_total: number | null
    inflow_periods: number
    outflow_periods: number
    best: number | null
    worst: number | null
    pct_periods_positive: number | null
  }
}

// Whether the FORTNIGHTLY panel is the fortnight that should be here. A half-month
// series cannot show its own staleness -- "August 01-15" reads as authoritative in
// mid-September too -- so the backend derives which period NSDL should have published
// by now and compares. See momentum/flows.py::freshness.
export interface FlowFreshness {
  loaded_period_end: string | null
  expected_period_end: string | null
  expected_period_label: string | null
  periods_behind: number
  behind: boolean
  publication_lag_days: number
  checked_on: string
  // The dated one-off verification (default 15 Sep 2026): is the load advancing on
  // its own? Distinct from `behind` -- one says a check is due, the other answers it.
  check_on: string | null
  check_due: boolean
  check_question: string
  auto_update: string
  market_as_of: string | null
  market_days_behind: number | null
  verdict: 'behind' | 'current' | 'unknown'
  hint: string | null
}

export interface SectorFlows {
  available: boolean
  freshness?: FlowFreshness
  period_end?: string
  period_label?: string
  prior_period_end?: string | null
  cadence?: string
  sectors: SectorFlowRow[]
  unmapped_nsdl_sectors: number
  market:
    | Array<{
        investor: string
        net_20d_inr_cr: number | null
        as_of: string | null
        scope: string
      }>
    | null
  notes?: { cadence?: string; dii?: string; sign?: string }
  hint?: string
  error?: string
}

// ---------------------------------------------------------------- trending sectors
export interface SectorMover { symbol: string; chg_pct: number }

export interface TrendingSector {
  rank: number
  sector: string
  members: number
  // True when the sector has fewer than min_sector_members, i.e. its median is noise.
  // Still returned so the member counts on screen add up to the universe.
  thin: boolean
  median_d1: number | null
  median_w1: number | null
  median_m1: number | null
  // Per horizon, because they differ: a name listed three weeks ago has a 1D change
  // but no 1M change, and is excluded from that median rather than counted as 0%.
  n_d1: number
  n_w1: number
  n_m1: number
  advances: number
  declines: number
  unchanged: number
  advance_pct: number | null
  top: SectorMover[]
  bottom: SectorMover[]
}

// The four NSE/AMFI taxonomy levels. NOTE the column names in sector_map are off by
// one from NSE's level names -- `broad_industry` is NSE's Industry and `industry` is
// its Basic Industry. momentum/trending.py::LEVELS is where that is written down;
// nothing here should re-derive it.
export type TrendLevel = 'broad' | 'sector' | 'industry' | 'basic'

export interface TrendLevelMeta {
  key: TrendLevel
  label: string
  nse_name: string
  column: string
  buckets: number
}

export interface TrendingSectors {
  available: boolean
  reason?: string
  as_of?: string
  anchors?: Record<string, string | null>
  horizons?: Array<{ key: string; label: string; sessions: number }>
  // ONE granularity per response. All four at once is ~120 KB to render the 12 rows
  // the page opens with, so the level is a request parameter with its own cache row.
  level: TrendLevel
  level_label?: string
  level_nse_name?: string
  levels?: TrendLevelMeta[]
  rows: TrendingSector[]
  universe_members?: number
  unmapped_members?: number
  min_sector_members?: number
  // Rows whose member count is below min_sector_members. Counted, not filtered: at
  // Basic Industry most buckets are thin, which is a real property of a 184-way split
  // of ~1,400 names rather than a defect. The UI offers to hide them.
  thin_rows?: number
  basis?: string
  notes?: Record<string, string>
}

export type TrendHorizon = 'd1' | 'w1' | 'm1'

// ------------------------------------------------------- recent recommendations
export interface RecentSession {
  trade_date: string
  scanned: boolean
  status: string
  candidates: number
  // What scan_run RECORDED producing. When it exceeds `candidates`, the rows were
  // pruned -- the session is not empty, it is unretained, and those are different
  // facts. rows_retained is false in that case.
  recorded_candidates: number | null
  rows_retained: boolean
  regime_state: string | null
  risk_multiplier: number | null
  names: Array<{
    isin: string
    symbol: string
    rank: number | null
    conviction: number | null
    sector: string | null
  }>
}

export interface RecentName {
  isin: string
  symbol: string
  sector: string | null
  // Every scanned session the name qualified on, gaps included.
  appearances: number
  // Only the consecutive run ending at its most recent appearance. Breaks on any
  // gap, because a name that dropped off and came back is a fresh setup. appearances
  // 6 / streak 1 is a name that keeps re-qualifying and keeps failing to hold.
  streak: number
  current: boolean
  appearance_pct: number | null
  best_rank: number | null
  worst_rank: number | null
  dates: string[]
  ranks: Record<string, number | null>
  first_seen: string
  last_seen: string
  latest?: {
    trade_date: string
    rank: number | null
    conviction: number | null
    rs_pctile: number | null
    close: number | null
    entry_ref: number | null
    stop: number | null
    one_r: number | null
    pct_book: number | null
    trader_sheet: boolean
    signals: string[]
    signal_labels: string[]
  }
}

export interface RecentResponse {
  available: boolean
  // 'summary' responses omit `sessions` and `names`; both arrive as [] from the
  // consumer's point of view, and `omitted` says which were left out so their
  // absence is not read as an empty window.
  view?: 'summary'
  omitted?: string[]
  reason?: string | null
  from?: string
  to?: string
  sessions_requested?: number
  sessions_in_window?: number
  // Appearance counts are out of THIS, not sessions_in_window: a session with no
  // scan is a run that did not happen, not a day the name failed to qualify.
  sessions_scanned?: number
  // The denominator the appearance counts actually use: sessions that ran AND still
  // hold their candidate rows. Equals sessions_scanned unless something was pruned.
  sessions_counted?: number
  scanned_dates?: string[]
  missing_dates?: string[]
  pruned_dates?: string[]
  coverage_note?: string
  sessions?: RecentSession[]
  names?: RecentName[]
  repeats: RecentName[]
  counts?: {
    distinct_names: number
    repeat_names: number
    one_off_names: number
    max_appearances: number
  }
  notes?: Record<string, string>
}

// Only the fields the UI reads. /api/health returns more; typing the whole thing
// would make every backend addition a frontend change.
export interface Health {
  status: 'ok' | 'degraded' | 'no_data'
  // Which commit is serving. null locally, where Render's env vars are unset.
  build?: {
    commit: string | null
    commit_full: string | null
    branch: string | null
    service: string | null
  }
  scan_trade_date?: string | null
  reasons?: string[]
}

// /api/live/scan -- the intraday re-scan on today's forming bar. PROVISIONAL.
export interface LiveCandidate {
  rank: number
  isin: string
  symbol: string
  sector: string | null
  conviction: number
  signals: string[]
  close: number
  entry_ref: number | null
  stop: number | null
  shares: number | null
  rs_pctile: number | null
  trader_sheet: boolean
}

export interface LiveRun {
  run_id: number
  at: string
  status: 'success' | 'failed'
  n: number
  added: string[]
  dropped: string[]
  error: string | null
}

export interface LiveScan {
  available: boolean
  reason?: string
  current?: boolean
  timeline?: LiveRun[]
  run_id?: number
  run_at?: string
  session_date?: string
  base_date?: string
  market?: 'pre' | 'open' | 'closed'
  quoted?: number | null
  unquoted?: number | null
  held_out?: number
  regime_state?: string | null
  candidates?: LiveCandidate[]
  added?: string[]
  dropped?: string[]
  compared_to?: string | null
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

// /api/macro -- the cross-market board (Kite only; S&P 500 and Brent are proxies).
export interface MacroRow {
  key: string
  label: string
  unit: string
  currency: 'INR' | 'USD'
  // 'kite' for everything except Brent, which is 'cnbc' or 'yahoo' (global_feed.py).
  source: string | null
  error?: string | null
  stale?: boolean
  disagree?: boolean
  // S&P only: the E-mini future, live while the cash index is shut.
  alt?: {
    label: string
    ltp: number | null
    change: number | null
    change_pct: number | null
    session: 'open' | 'closed'
    stale: boolean
    disagree: boolean
  }
  proxy: boolean
  note: string | null
  instrument: string | null
  expiry: string | null
  session: 'open' | 'closed'
  ltp: number | null
  open: number | null
  high: number | null
  low: number | null
  prev_close: number | null
  change: number | null
  change_pct: number | null
  volume: number | null
  last_trade_time: string | null
  // INR prices restated in USD at the live USD/INR. `headline` puts it first on the tile.
  usd?: {
    unit: string
    headline: boolean
    decimals: number
    ltp: number | null
    prev_close: number | null
    high: number | null
    low: number | null
    change: number | null
    change_pct: number | null
  }
}

export interface MacroBoard {
  as_of: string
  kite_error: string | null
  any_open: boolean
  board: MacroRow[]
}

export interface MacroIntraday {
  as_of: string
  series: Record<string, { date: string; t: string[]; close: number[]; close_usd?: (number | null)[] }>
}

// /api/arbitrage -- cash & carry and calendar spreads over every NSE future (Kite).
// Fractions throughout: 0.065 = 6.5%. `exec_*` are null when a book is empty.
export interface ArbCarry {
  name: string
  kind: 'stock' | 'index'
  tradingsymbol: string
  expiry: string
  days: number
  spot: number
  fut: number
  basis_pts: number | null
  basis_pct: number | null
  basis_ann: number | null
  exec_long_pct: number | null
  exec_long_ann: number | null
  exec_rev_pct: number | null
  net_long_ann: number | null
  edge_long: number | null
  net_rev_ann: number | null
  edge_rev: number | null
  executable: boolean
  lot: number | null
  contract_value: number | null
  oi_contracts: number | null
  volume_contracts: number | null
  fut_spread_bp: number | null
  spot_spread_bp: number | null
  expiry_today: boolean
  rv_z: number | null
}

export interface ArbCalendar {
  name: string
  kind: 'stock' | 'index'
  near: string
  far: string
  near_expiry: string
  far_expiry: string
  near_days: number
  gap_days: number
  near_px: number
  far_px: number
  spread_pts: number | null
  spread_pct: number | null
  fwd_ann: number | null
  near_carry_ann: number | null
  kink: number | null
  exec_short_pct: number | null
  exec_long_pct: number | null
  net_short_ann: number | null
  edge_short: number | null
  net_long_ann: number | null
  edge_long: number | null
  executable: boolean
  lot: number | null
  far_oi_contracts: number | null
  far_volume_contracts: number | null
  far_spread_bp: number | null
  near_spread_bp: number | null
}

export interface ArbIndex {
  name: string
  spot: number | null
  curve: { expiry: string; days: number; fut: number; basis_pts: number | null; basis_ann: number | null }[]
}

export interface ArbBoard {
  as_of: string
  market: 'pre' | 'open' | 'closed'
  quoted: number
  requested: number
  fetch_ms: number
  carry: ArbCarry[]
  calendar: ArbCalendar[]
  indices: ArbIndex[]
  summary: {
    underlyings: number
    futures: number
    median_stock_carry_ann: number | null
    carry_above_hurdle: number
    reverse_opportunities: number
    calendar_rich: number
    calendar_cheap: number
    executable_share: number | null
  }
  params: { hurdle: number; cost_cc: number; cost_cal: number }
  defaults: {
    hurdle: number
    cost_cc: number
    cost_cal: number
    cost_cc_breakdown: Record<string, number>
    cost_cal_breakdown: Record<string, number>
  }
}

async function get<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { ...init, headers: { Accept: 'application/json', ...(init?.headers ?? {}) } })
  if (!res.ok) {
    // The backend returns {detail: "..."} for 4xx/5xx. Surface that text: a 403 on an
    // unverified security is information the operator needs, not a generic failure.
    let detail = `${res.status} ${res.statusText}`
    try {
      const body = await res.json()
      if (body?.detail) detail = String(body.detail)
    } catch {
      /* non-JSON body: keep the status line */
    }
    throw new ApiError(res.status, detail)
  }
  return (await res.json()) as T
}

export const api = {
  liveStatus: () => get<LiveStatus>('/api/live/status'),
  liveQuotes: (symbols: string[]) =>
    get<LiveQuotes>(`/api/live/quotes?symbols=${encodeURIComponent(symbols.join(','))}`),
  liveSession: (request_token: string) =>
    get<{ user: string | null }>('/api/live/session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ request_token }),
    }),
  liveScan: () => get<LiveScan>('/api/live/scan'),
  macro: () => get<MacroBoard>('/api/macro'),
  macroIntraday: () => get<MacroIntraday>('/api/macro/intraday'),
  arbitrage: (p?: { hurdle?: number; cost_cc?: number; cost_cal?: number }) => {
    const q = new URLSearchParams()
    if (p?.hurdle !== undefined) q.set('hurdle', String(p.hurdle))
    if (p?.cost_cc !== undefined) q.set('cost_cc', String(p.cost_cc))
    if (p?.cost_cal !== undefined) q.set('cost_cal', String(p.cost_cal))
    const qs = q.toString()
    return get<ArbBoard>(`/api/arbitrage${qs ? `?${qs}` : ''}`)
  },
  optionsChain: (name: string) => get<OptionChain>(`/api/options/${encodeURIComponent(name)}`),
  optionsBoard: () => get<OptionsBoard>('/api/options/board'),
  optionsHedge: (index = 'NIFTY') => get<OptionsHedge>(`/api/options/hedge?index=${encodeURIComponent(index)}`),
  health: () => get<Health>('/api/health'),
  regime: () => get<Regime>('/api/regime'),
  scan: (limit = 100) => get<ScanResponse>(`/api/scan?limit=${limit}`),
  snapshot: (isin: string) => get<Snapshot>(`/api/snapshot/${encodeURIComponent(isin)}`),
  factors: () => get<FactorUniverse>('/api/factors'),
  factorTilt: () => get<FactorTilt>('/api/factors/tilt'),
  news: (isin: string, days = 7, binMinutes = 30) =>
    get<NewsBlock>(`/api/news/${encodeURIComponent(isin)}?days=${days}&bin_minutes=${binMinutes}`),
  newsBoard: () => get<NewsBoard>('/api/news/board'),
  history: (isin: string, from?: string) =>
    get<History>(
      `/api/history/${encodeURIComponent(isin)}${from ? `?from=${from}` : ''}`,
    ),
  flows: () => get<SectorFlows>('/api/flows'),
  flowHistory: (sector: string, periods = 60) =>
    get<SectorHistory>(
      `/api/flows/${encodeURIComponent(sector)}?periods=${periods}`,
    ),
  trendingSectors: (level: TrendLevel = 'broad') =>
    get<TrendingSectors>(`/api/trending-sectors?level=${level}`),
  recent: (days = 10) => get<RecentResponse>(`/api/recent?days=${days}`),
  // The strip's cut: repeats, counts and coverage, without the session grid or the
  // full name list. 75 KB -> ~8 KB, and the dashboard renders from `repeats` alone.
  recentSummary: () => get<RecentResponse>('/api/recent?view=summary'),
  sectors: () =>
    get<{ as_of: string | null; scan_available: boolean; sectors: Array<{
      sector: string; sector_rank: number; median_rs: number; candidates: number
    }>; source?: string }>('/api/sectors'),
}

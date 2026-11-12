# Momentum tracker

A daily momentum scanner over NSE equities, served from Render behind a login, with
its data in Supabase. Prices come from **Kite Connect** into the tracker's own `mkt`
schema. The nse-eod pipeline's tables add detail (delivery %, NSE turnover, the
corporate-action feed) and are never a dependency.

| Route | Surface |
|---|---|
| `/` | Dashboard: regime, intraday live scan, trending sectors, sectoral liquidity, shortlist (with deal and ex-date tags), factor tilt, shortlist news, options read, sentiment |
| `/snapshot/:isin` | One name: chart (deals, S/R, patterns, drag-to-measure; from the option chain: stepped OI walls and max pain, the ±1σ expected-move cone, build-up dots, event marks, an IV-vs-realised pane), positioning by strike, metrics, the live option chain with the stop measured in implied sigmas, factor exposures, news |
| `/factors` | The universe ranked on any style factor |
| `/markets` | Live cross-market board: NIFTY, SENSEX, USD/INR, gold, S&P 500, Brent |
| `/arbitrage` | Live cash & carry, reverse carry and calendar spreads over every NSE future |
| `/options` | Every F&O stock ranked on its option chain: IV and percentile, expected move, skew, PCR, max pain, OI build-up, events priced; a live chain per row; the cost of a NIFTY put under the shortlist |
| `/history` | The last two weeks of shortlists |
| `/guide` | The in-app manual for whoever reads the screen ([frontend/src/routes/Docs.tsx](frontend/src/routes/Docs.tsx)) |

User-facing changes are in [CHANGELOG.md](CHANGELOG.md); deployment is in
[DEPLOY.md](DEPLOY.md). Locally it runs at **http://localhost:8000** (see *Local
run* for the two settings a local run needs).

```
Z:\momentum_tracker   (this app -- writes only `momentum` and `mkt`)
Z:\nse_eod_pipeline   (optional enrichment; read, never written)
```

---

## Quick start

```bat
uv venv --python 3.11
uv pip install -e ".[dev]"
copy .env.example .env          :: then edit DATABASE_URL if needed

.venv\Scripts\python -m cli migrate         :: creates the `momentum` schema
.venv\Scripts\python -m cli load-sectors    :: loads the sector classification
.venv\Scripts\python -m cli recompute-scan  :: builds today's scan
start.bat                                   :: builds the UI and serves :8000
```

`start.bat` runs `doctor` before serving, so a stale or missing scan is reported
before you look at the screen rather than after.

---

## What this app is, and is not

**Is:** an end-of-day scanner and viewer. The 16:30 IST scan reads the latest session
in `mkt.eod`, ranks the verified and liquid universe, evaluates five timing cells,
sizes each candidate off 1R, and charts any verified name. Around it sit context
layers. None of them feeds the shortlist:
- an intraday re-scan on Kite's forming bar
- bulk and block deals
- style factor exposures
- GDELT news volume and sentiment
- a live markets board
- a live futures arbitrage screen
- option-chain analytics per name: implied vol, expected move, skew, open-interest
  positioning and the events the term structure prices

**Is not:** a backtester, an order router, an intraday signal system, or a position
book. A small set of users log in through `auth_users.json`; there are no roles.
Entries are **next-open references** --
the bar that fires a signal has already closed, so the earliest executable price is
the next session's open.

> **Signals, not recommendations. No edge established -- these cells are unbacktested
> detectors.**
>
> Nothing in this repo validates that any of the five cells has an edge: no backtest,
> no walk-forward, no out-of-sample check. The tool reports what fired and what a
> 1R-sized position would look like. It makes no claim that acting on it is
> profitable.
>
> That line is defined once in `app/config.py::DISCLAIMER`, returned in `/api/scan`
> and `/api/regime` meta so API consumers inherit it without having to know to add
> it, and rendered above the fold on every page. It can be hidden for the current
> page load and returns on reload -- deliberately, because a caveat that can be
> permanently dismissed is not a caveat.

### Read-only on the pipeline, enforced by Postgres

> **History:** since 2026-09-28 the scan reads the tracker's own `mkt` schema, filled
> from Kite (see *Market data from Kite*). The guarantee below still holds for every
> pipeline table the tracker reads for enrichment.

`app/db.py` opens every session with `default_transaction_read_only = on`. A write
against `bronze`/`silver`/`gold` raises `ReadOnlySqlTransaction` rather than
succeeding. The one writer path is `connection(writable=True)`, used only by
`momentum/store.py` for this app's own schema -- a single greppable token, so "who
can write?" is answerable by search.

`tests/test_db_readonly.py` pins this. For a stricter deployment, give the app its
own Postgres role with `SELECT` on the pipeline schemas and full rights on
`momentum` only.

### Verified securities only

Candidate selection **joins** `gold.tradeable_universe`, which the pipeline rebuilds
nightly containing only rows whose `silver.security_quality.status` is `verified`
(all 2,871,690 rows carry it). A join cannot be forgotten in a later edit the way a
filter can -- drop it and the query returns nothing, which is a loud failure rather
than a silent leak.

`/api/snapshot` and `/api/history` re-check the status independently and return
**403** for an unverified name, because those routes accept any ISIN by URL.

---

## What the pipeline does NOT have

Three things the spec asked for are genuinely absent from the database. None of them
is synthesized; each has a config hook and a `TODO`.

| Wanted | Reality | What the app does |
|---|---|---|
| **Sector** | `silver.security_master.sector` is **100% NULL** (0 of 7,083) | Loaded from an external classification into `momentum.sector_map`. See below. |
| ~~**Index / benchmark**~~ | **RESOLVED 2026-09-03.** The same all-index file carries the real **Nifty 50** level. | `BENCHMARK=NIFTY 50` read from `silver.index_daily`; `BENCHMARK_IS_PROXY=false`, so the ETF-proxy caveat no longer renders. |
| ~~**India VIX**~~ | **RESOLVED 2026-09-03.** The pipeline now ingests NSE's all-index close file into `silver.index_daily`, which carries `INDIA VIX` with full OHLC from 2020-01-01. | Live. `VIX_TABLE=silver.index_daily`, `VIX_SYMBOL=INDIA VIX`. See below. |
| **Earnings / PEAD** | No results-date feed. `corp_action_event` carries `AGM`/`EGM`, which are **meeting** dates. | `earnings: null`, `pead_flag` always 0. The conviction term is wired with weight `CONV_W_PEAD` and contributes nothing. `EARNINGS_TABLE` activates it. |

Treating AGM as an earnings date, or realized vol as a VIX, would have produced
plausible-looking numbers driven by nothing. The absence is reported instead.

### India VIX and the real index

Both now come from the pipeline's `silver.index_daily`, populated from NSE's
all-index close file (see the pipeline README for the endpoint and the parsing
traps). The tracker only **reads** it -- it does not scrape NSE, and the read-only
guarantee is untouched.

```
VIX_TABLE=silver.index_daily      VIX_SYMBOL=INDIA VIX
BENCHMARK_TABLE=silver.index_daily  BENCHMARK_INDEX_KEY=NIFTY 50
BENCHMARK=NIFTY 50                BENCHMARK_IS_PROXY=false
```

**The VIX percentile is strictly backward-looking.** The window is the
`VIX_PCTILE_WINDOW` (252) sessions *ending* at the scan date, ranked with `<=`
against that window only. Ranking against the full series would let a 2026 reading be
scored against 2020's COVID spike -- information that did not exist on the day -- and
would make every historical regime call quietly optimistic. Below 30 sessions the
reader returns the level with `status: "no_history"` and **no** percentile, because
"85th percentile" of four observations is not a statement about anything.

**A low VIX does not upgrade the regime.** Only the high tail feeds the rule:
`vix_extreme` gates `risk_on` off and can force `risk_off`. A depressed VIX is
deliberately *not* read as permission to size up -- complacency precedes several of
the worst drawdowns on record, and this app has no evidence either way. The
percentile is reported in full so a low reading is visible without being acted on.

`VIX_EXTREME_PCTILE=0.85` is a round number, not a fitted one. Same caveat as
`REGIME_POLICY`: it should be set by a backtest, not by preference.

**`BENCHMARK_IS_PROXY` is kept, not deleted.** Pointing `BENCHMARK` back at a
tradeable symbol (NIFTYBEES, a sector ETF) is still legitimate, and it must re-raise
the caveat when it happens -- an ETF's NAV premium/discount widens under stress in
the direction that matters, so the error is correlated with the decision rather than
merely noisy. Unset `BENCHMARK_TABLE` and set the flag true to go back.

#### The VIX colour band

The VIX card is coloured from its **trailing 252-day percentile**, and the band is
assigned by the backend (`regime.verdict_vix`) rather than re-derived in the browser.
That matters because `extreme` is exactly `vix_extreme_pctile` -- the same threshold
that gates `risk_on` off and can force `risk_off`. A cut-off invented in the frontend
could colour the card differently from the rule that actually moved position sizes,
and nothing on screen would say which was lying. `/api/regime` returns `vix_verdict`
and `vix_bands` so the legend cannot drift from the rule either.

**Three bands, and the bottom one is grey, not green.** A depressed VIX is not
evidence of a calm market -- it is the condition under which a gap happens without
warning. Green would read as "size up", a recommendation this app has no basis to
make and which the regime rule explicitly refuses: only the **high** tail feeds the
risk decision. So there is no green on the card at all, and no fourth "calm" band.

| Percentile | Band | Colour |
|---|---|---|
| `< 0.60` | normal | grey |
| `0.60` to `vix_extreme_pctile` | elevated | amber |
| `>= vix_extreme_pctile` (0.85) | extreme | red — gates `risk_on` off |

No reading at all returns `null`, which renders muted rather than as "normal": an
absent feed coloured like a measured, unremarkable one is the specific dishonesty this
app is built to refuse.

### Sectors

`momentum load-sectors` reads `Z:\India_Equities_Screener_Classification.xlsx`
(5,898 rows; 2,924 tagged `NSE` with a ticker and a sector) and writes
`momentum.sector_map`.

The source is keyed on **NSE symbol**, but the table is keyed on **ISIN**: symbols
change, and a symbol-keyed map would silently drop a company's sector on the day it
renamed. Resolution happens once at load time through
`silver.security_master.symbol_history`.

Results: **2,806 of 2,924 resolved**; 117 unresolved (BSE numeric codes mislabelled
`NSE`, plus long-delisted names); 58 stored as `confidence='low'` because the source
workbook's own `Match Score` is below 95. Coverage of the gated universe is **93.1%**
(1,413 of 1,518), across 12 sectors.

Unmapped names get `sector = NULL` and are **excluded** from sector ranking -- never
bucketed into an "Unknown" sector, which would invent a peer group of unrelated
companies that could then top the ranking. A sector with fewer than
`MIN_SECTOR_MEMBERS` (default 10) gated members is not ranked either: a median over
four names is noise.

---

## Three sector views, and why they disagree

There are now three sector surfaces on the dashboard and they answer three different
questions on three different clocks. They disagree constantly; that is what they are
for, not a bug to reconcile.

| Panel | Statistic | Clock | Source |
|---|---|---|---|
| **Trending sectors** | median member's % change, 1D / 1W / 1M, at 4 granularities | daily | price, `gold.eod_adjusted` |
| **Sectoral liquidity** | FPI net investment | fortnightly | money, NSDL via `nsdl_fpi` |
| Shortlist `sector_rank` | median member RS percentile | 126d, skipping 5 | price, `selection.py` |

`sector_rank` is deliberately slow: it looks back 126 days and **skips the last five
sessions** so a one-week spike cannot buy its way onto the list. That means it cannot
tell you what a sector did today, which is exactly what Trending sectors is for. A
sector leading on 126-day RS but red over 1W is rolling over, and no single one of
these numbers says so.

### Trending sectors is NOT a sector index

The headline is the **median member's percentage change, equal-weighted** over the
gated universe. Median for the reason `selection.sector_ranking` uses it: one 20%
mover would carry a flat sector to the top of a mean ranking, and the panel would
report leadership that one name manufactured.

There is no market-cap weighting because this database has **no share count and no
free float** -- `silver.security_master` carries neither. So a published sector index
(NSE's, Groww's, anyone's) will disagree with these numbers, sometimes by a lot when a
sector's largest name diverges from its median. `basis` in the payload says so and the
panel prints it above the table, because a board that looks like a sector index and is
not one invites exactly that comparison.

Other properties worth knowing:

* **Population is the gated universe** -- verified, on the series whitelist, above the
  ADV and price floors. The same population as `breadth_pct` and `rs_pctile`, so three
  numbers on one screen are measured over one set of names.
* **Horizons are trading sessions**, read from `bronze.trading_calendar` (1 / 5 / 21).
  A calendar-day rule would compare Monday against Sunday and find no bar.
* **A missing bar is an exclusion, not a zero.** A name with no close on an anchor
  session drops out of that horizon's median rather than counting as 0%, which would
  drag the median toward flat. Each horizon therefore carries its own member count.
* **Unmapped names are excluded**, never bucketed as "Unknown" -- that would invent a
  peer group of unrelated companies which could then top the ranking.
#### Four granularities, and a column-naming trap

`momentum.sector_map` stores the full NSE/AMFI four-level taxonomy and **all four
columns are 100% populated** (2,806 of 2,806), so all four are selectable. The finer
two are what a published trending-sectors board shows.

| `level=` | `sector_map` column | NSE's name for it | Buckets | Example |
|---|---|---|---|---|
| `broad` (default) | `broad_sector` | Macro-Economic Sector | 12 | Industrials |
| `sector` | `sector` | Sector | 22 | Metals & Mining |
| `industry` | `broad_industry` | Industry | 58 | Realty, Gas |
| `basic` | `industry` | Basic Industry | 184 | Leather And Leather Products, Education, Copper |

**The trap:** the workbook's column names are off by one from NSE's level names. The
column called `industry` is NSE's **Basic** Industry, and NSE's `Industry` lives in the
column called `broad_industry`. Read them the obvious way and the numbers still
render — they just describe a different partition than the label claims.
`trending.LEVELS` is the single place that mapping is written down, and
`test_levels_get_finer_in_the_declared_order` fails if the two are ever swapped.

`broad` is the default because it matches the shortlist's sector column and the
liquidity panel, so the page agrees with itself until you ask for more.

**One level per response, one cache row each.** All four in a single payload is 276
sector rows with their named movers, ~116 KB, to render the 12 rows the page opens
with. Measured per level: broad 7 KB, sector 12 KB, industry 27 KB, basic 71 KB. The
frontend keeps every level it has fetched, so re-selecting one is instant, and all
four are warmed by the nightly `build-cache`.

#### Thin buckets are the price of granularity

At Basic Industry the median bucket holds ~8 gated names and 124 of 165 fall below
`min_sector_members`. That is a real property of splitting ~1,400 names 184 ways, and
it is the same objection `min_sector_members` already encodes for `sector_rank`: a
median over four names is noise.

So there is **one** threshold, not a looser second one invented for the fine levels —
that would relocate the arbitrariness rather than remove it. Every row is returned,
sub-floor rows carry `thin`, `thin_rows` counts them, and the panel offers to hide
them (165 rows → 41 at Basic). The operator decides what to trust.

---

## The last two weeks

`/history` shows the trailing N trading sessions of shortlists, and `momentum.candidate`
already held every one of them -- nothing new is stored.

**The window is trading sessions, and gaps are shown rather than closed.** Sessions
with no successful scan are rendered as their own greyed column. This is the whole
reason the window is not "the last N scans": if missing runs were dropped, a week the
scanner never ran would look like a week in which nothing qualified, and those are
opposite conclusions drawn from the same blank screen. Appearance counts are stated
out of the sessions that **ran**, and `coverage_note` carries that denominator into
the payload.

**`appearances` and `streak` are both reported because they differ.** `appearances`
counts every scanned session a name qualified on, gaps included. `streak` counts only
the consecutive run ending at its most recent appearance and breaks on any gap -- the
same rule `churn.py` uses for `days_on_list`, because a name that dropped off for a
week and came back is a fresh setup, not a continuation.

The disagreement is the informative part: **appearances 6 / streak 1** is a name that
keeps re-qualifying and keeps failing to hold, which is a different animal from
appearances 6 / streak 6, and on any single morning the two look identical.

The dashboard carries the one-line version ("Seen before": today's names that also
appeared earlier, with their counts) and links here. It requests `?view=summary`,
which drops the session grid and the full name list -- 75 KB to 12 KB, measured, for a
strip that renders from the repeats alone.

---

## Is the FPI panel actually current?

The sectoral liquidity panel is **fortnightly**, and that makes staleness invisible in
a way a daily number never is. "August 01-15, 2026" is a correct, deliberate,
authoritative-looking label in mid-August and an equally authoritative-looking one in
mid-September. Telling them apart needs NSDL's publication calendar plus arithmetic
nobody does while reading a dashboard.

So `flows.freshness()` does the arithmetic: it derives which half-month period should
exist by now -- period ends on the 15th and the last day of each month, plus
`flows_publication_lag_days` (7) of publication lag -- and compares it to what is
loaded. The lag is deliberately generous; the job is to catch a loader that stopped
running, not to race NSDL by a day. A banner that cried wolf every 1st and 16th would
be trained out of usefulness inside a month.

The verdict appears in three places: the `freshness` block of `/api/flows`, a banner
on the panel, and a `--- sectoral liquidity ---` section in `momentum doctor`. It is
**not status-affecting** -- a stale FPI panel does not stop the app serving, so
`doctor` warns and leaves its exit code alone, the same line `/api/health` takes on a
missing sector map.

`flows_check_on` (default **2026-09-15**) adds a dated one-off note asking a specific
question: does the fortnightly load advance **by itself** on the first period boundary
after the NSDL scrape moved to the cloud (`.github/workflows/nsdl-flows.yml`, weekdays
14:00 UTC)? Before that it was fed by hand from the workstation share, so it had never
been observed crossing a boundary unattended. Set it to `None` once the answer is
known -- that retires the note without disabling the general staleness check, which is
permanent.

One caveat the payload states explicitly: the verdict describes **the database now
serving the page**. The workstation DB and the cloud DB are loaded by different jobs
and can legitimately disagree.

---

## The scan

```
1,518  passed the liquidity/safety gate   (verified ∩ in_universe ∩ ADV ≥ ₹1cr ∩ close ≥ ₹20)
1,303  had enough history                 (≥ 260 bars: 252 for the 52w high, 220 for SMA200+slope)
  261  cleared the RS cut                 (top 20% by vol-adjusted momentum)
   11  fired a TIMING trigger             ← the shortlist
```

Run it with `momentum recompute-scan`, intended **after** the pipeline's ~19:00 IST
`run-daily`. It is idempotent: a scan is keyed by `trade_date`, and recomputing a
date replaces it. Appending would leave two generations of candidates for one date
and every downstream count (candidate count, prospective heat, sector weights) would
silently double.

### Indicators

Wilder smoothing where standard, with `alpha = 1/n` and a mean-of-first-n seed --
**not** `ewm_mean(span=n)`, whose `alpha = 2/(n+1)` is nearly twice as responsive at
n=14 and would quietly make every ATR-derived stop too tight.
`tests/test_indicators.py` pins this against hand-computed values, including a test
that fails if the two are ever swapped.

ATR(14) · RSI(14) · RSI(2) · ADX(14) · SMA 20/100/200 · Donchian 55/20 · realized vol
(126d log returns) · 52-week high (on closes)

Indicators are computed **per security**, never over a stacked panel: a single
`rolling_mean(200)` across a concatenated frame would average one company's last bars
into the next company's first ones and return a plausible wrong number.

### Signals

Each is a module with one interface returning `{fired, entry_ref, stop, one_r, meta}`,
and every threshold is config. A signal returns `fired=False` whenever an input is
`None` -- "we don't know" must never be reported as "yes".

| Cell | Kind | Rule |
|---|---|---|
| `ma_crossover` | timing | SMA20 **crosses** above SMA100 on the last bar, and close > SMA200 |
| `donchian55` | timing | Highest close of 55 bars, clearing the **prior** 55-high by ≥ 0.25 ATR, volume ≥ 2× 20-bar median, not a circuit day |
| `squeeze` | timing | ATR(14) ≤ 0.7 × ATR(14) 20 bars ago, break above the prior 20-bar high, volume ≥ 1.5× median |
| `pullback` | timing, **trader sheet** | Close above a **rising** SMA200, a 5-day low within 2% of a rising SMA20/50, RSI(2) crossing **up** through 10. Stop below the swing low |
| `ts_momentum` | **context** | 90-day return (skip 5) > 0 |

**A candidate needs a timing trigger, not just any signal.** `ts_momentum` is
context: nearly every strong-RS name passes "90-day return positive", so when any
firing signal qualified a candidate the shortlist came out at **261 names** — the
entire strong-RS set. It now feeds conviction only.

Only timing cells contribute a **stop**, for the same reason. `ts_momentum` carries
the standard ATR scaffold so the shared sizing path handles it uniformly, but it is
not the reason for the trade — and when it was allowed to compete, its 2×ATR stop
came out tighter than a pullback's swing-low stop and silently defined the risk on a
dip trade.

**The squeeze cell is named after what it measures.** It detects volatility
contraction followed by expansion: ATR has tightened, price breaks the prior 20-bar
high, volume confirms. Nothing in it measures whether successive pullbacks got
shallower or whether volume dried up between waves, so it will miss a multi-wave
contraction that finished tightening more than 20 bars ago, and it will catch a plain
low-volatility drift that happens to break out. `meta` carries
`detects="contraction_then_expansion"` and `successive_pullbacks_checked=false`.

This cell previously carried the name of a well-known chart pattern it never actually
checked. The detection arithmetic is unchanged; only the name was wrong. A cell that
genuinely measures successive-pullback structure is **future work** and is not
implemented -- it would be a separate cell with its own logic, not a rename of this
one. (See `momentum/signals/squeeze.py` for the only remaining reference to that
pattern.)

### The volume pane: compressed, not capped

Autoscaled, the pane is governed by its single largest bar. Measured across eight
shortlisted names, **the maximum ran 42x to 115x the median**, so a typical session
rendered at under 1% of the pane height.

The first fix capped the scale at 5x the 20-day median and painted clipped bars amber.
That hid the size of exactly the days that matter. Since 2026-09-28 nothing is clipped.
The pane draws `f(volume)`, with `f` chosen by the user (`VOL_SCALES` in
`PriceChart.tsx`):

| Scale | f | Effect |
|---|---|---|
| **√ (default)** | `sqrt(v)` | a 100x spike stands 10x tall; spikes keep order and differences, ordinary days stay visible |
| Log | `log10(1+v)` | equal ratios are equal heights |
| Linear | `v` | the raw picture |

The axis and hover legend invert `f`, so every number shown is real shares. Bars at
`chart_volume_spike_mult` (4) x the 20-day median are amber and counted in
`meta.volume_spikes`. The hover tip carries shares, the multiple of the median,
delivery % and turnover (NSE's figure from the pipeline where present, otherwise an
estimate, flagged `turnover_is_nse`) and that day's deals. Deal marks sit in headroom
above the bars; see *Bulk and block deals*.

Two related fixes from the capped version still stand:

* **Pane heights.** `setStretchFactor` must run *after* every `addSeries`, because
  `chart.panes()` only returns panes that exist and the indicator panes are created by
  those calls. Setting it earlier sized pane 0 alone and left the rest at the default
  — and it looks like it worked, because the chart still renders.
* **The axis.** A chart-level `localization.priceFormatter` overrides every series'
  own `priceFormat`, so share counts rendered as `100000.00` and RSI as `100.00`. It is
  gone (lightweight-charts already defaults to 2-decimal prices, which is all it was
  doing), and volume now formats in lakhs and crores.

### Trendlines, chart patterns and breakouts

`momentum/patterns.py` finds, from the same confirmed swing pivots the S/R zones use:

* **Trendlines** — sloping support and resistance fitted through two or more pivots
* **Patterns** — double top / bottom, head & shoulders and its inverse, rectangle,
  ascending / descending / symmetrical triangle, flag, pennant
* **Breakout state** — whether price closed beyond the boundary, on what volume, and
  the textbook measured target

Implemented against the definitions in Wright Research's *Breakout Pattern: Meaning and
Trading Strategy*. **Nothing here is backtested.** These are geometric descriptions of
bars that have already closed; the literature the definitions come from is not evidence
that the shapes work.

#### A trendline is not any two points joined up

A candidate line is drawn through every pair of same-type pivots at least
`trend_min_span` apart, then kept **only if price respected it**: for a resistance
line, no close may exceed it by more than the tolerance anywhere between its endpoints.
A line price has already cut through is not a line anyone is trading against. That
single validity rule is what turns hundreds of candidates into a handful.

Lines are scored by touches first — a third pivot on the same line is the entire reason
trendlines are interesting — then by span. Near-duplicates (two lines sharing two
pivots) are dropped, and lines projecting more than `trend_max_dist_atr` from the close
are dropped as unreachable. Each ships as **two points**, because a straight line is
defined by its endpoints and a value per bar would be inventing data.

#### Four states, and the one that matters

| State | Meaning |
|---|---|
| `confirmed` | broke the way the shape implies |
| `invalidated` | broke the **other** way — the shape was wrong |
| `failed` | broke correctly, then closed straight back inside (the fakeout) |
| `forming` | not yet resolved |

**`invalidated` is the one that had to be added.** A double top is a claim that price
breaks *down* through the neckline. The first working version tested both boundaries
symmetrically, so a double top whose price later broke *up* came back labelled a
successful breakout — and every name in the sample carried a confirmed double top, a
confirmed double bottom and a confirmed head & shoulders at once. That is the
faces-in-clouds failure this module exists to avoid rather than exhibit.

So a reversal shape now carries two levels with different meanings: a **trigger**
(break it in the bias direction → confirmed) and an **invalidation** (break it the
other way → invalidated). Whichever is hit first decides, because that is the order a
trader would have met them. `tests/test_patterns.py` pins it.

#### Volume, fakeouts and staleness

* A break is **volume-confirmed** at `pattern_volume_mult` (1.5) × the 20-day median.
  Low-volume breaks are *shown, not hidden* — the article names them as the classic
  fakeout signature, and suppressing them would hide the warning.
* A break that closes back inside within `pattern_fakeout_bars` is reported `failed`
  rather than quietly dropped.
* A pattern whose story finished more than `pattern_max_age` (40) sessions ago is
  dropped. Shapes still `forming` are kept at any age — unresolved means live. Without
  this every chart carried every pattern in the textbook, "broken" only because price
  had moved at some point in the past year.

Targets are the textbook measured move — the pattern's height projected from the break.
Reported because it is the convention and because it is checkable, **not** because
price is expected to reach it.

### Support and resistance

Swing highs and lows are located, clustered into price **zones**, and scored by touch
count discounted for age. A zone below the close is support, above is resistance. They
are drawn as dotted lines on the ticker chart (toggle: **S/R zones**) with the full
evidence in a table beneath it.

**Each zone toggles individually** — as its own chip in the chart's *Shapes* row
(labelled with the price, e.g. `S 597.00`) and as a row in the table below. The swatch
on both is the colour of the line it controls, so the table is also the chart's
legend. Hidden zones stay listed but dim, because "not shown" must not look like "not
found". Visibility is owned by `PriceChart`, which draws the lines, so a row and its
line cannot disagree.

This is *one reproducible definition* of a notoriously subjective idea, not the
definitive levels. Two competent traders mark different lines on the same chart. What
is guaranteed is that the same inputs always give the same zones, that every zone
names the dated bars that formed it, and that the parameters deciding the answer are in
config rather than hidden.

**Unbacktested, like the five cells.** `touches` counts history; it does not predict.

| Setting | Default | What it decides |
|---|---|---|
| `sr_pivot_span` | 5 | bars either side of a pivot — and the confirmation lag |
| `sr_lookback` | 250 | sessions searched (~1 year) |
| `sr_cluster_atr` | 0.75 | cluster tolerance, in ATRs |
| `sr_min_touches` | 2 | a price touched once is a high, not a level |
| `sr_max_zones` | 6 | past this the chart stops being readable |
| `sr_max_dist_atr` | 8.0 | zones further away are dropped as unreachable |

Four decisions worth knowing about:

**The last `sr_pivot_span` sessions never contain a pivot.** A swing high is only
knowable once 5 further bars have closed below it. This is deliberate — the
alternative is the classic repainting indicator, a level that appears at today's high,
looks prescient, and vanishes tomorrow when price exceeds it. Every zone here was
formed by bars that had already closed, the same discipline as the next-open entry
rule. `confirmation_lag_sessions` is in the payload so the UI can explain why nothing
is marked at this week's high.

**Zones, not lines.** Price turns in a region; a hairline at 1,247.30 implies a
precision the observation cannot support. The tolerance scales with ATR because "are
these two turns at the same level?" means something different for a name that moves 1%
a day than for one that moves 6%.

**Clustering measures the span from the cluster's low, not the previous point.** The
obvious implementation is single-linkage and it *chains*: a ladder of pivots each just
inside the tolerance merges into one enormous band. On the first name tested that
produced a "level" spanning 227.80–312.00 — 37% of the share price, 14 touches, top of
the ranking, and visually indistinguishable from a tight level. Measuring from the
cluster low bounds every zone at the tolerance by construction. The cost is that a
level sitting exactly on a boundary can split into two adjacent zones, which is the
better failure: two tight zones are readable, one 37% band silently claims something
false.

**Distant zones are dropped.** A level 20 ATR below the close is a true fact about last
year and useless on a chart being read to decide something today. It also crowds out
levels that are in play.

**"No resistance" is an observation, not missing data.** For a momentum shortlist most
names sit at or near 52-week highs, so there genuinely is nothing overhead. The panel
says so in words, because an empty half-table and a failed computation look identical.

### Risk and sizing

```
risk_budget = BOOK_VALUE × RISK_PCT × regime_multiplier
shares      = floor(risk_budget / one_r)          # whole shares
one_r       = entry_ref − stop
```

Sizing off 1R rather than a fixed rupee amount means every position risks the same
money regardless of the stock's volatility: a wide-ATR name gets fewer shares. The
`floor` matters -- rounding up would breach the risk limit.

Refusals rather than clamps: a stop at or above entry gives 0 shares and
`invalid_one_r` (clamping would hide a signal bug behind a plausible size), and a 1R
larger than the whole budget gives 0, not 1.

Caps are **flags**, not enforcement. `max_position_pct` and `sector_cap` are checked;
`portfolio_heat_cap` cannot be, because real heat is open risk across positions held
and this app has no position book. What is reported is `prospective_heat` -- the risk
the shortlist *would* add if every candidate were taken at full size.

### Regime

| State | Condition | Multiplier |
|---|---|---|
| `risk_on` | Index above a **rising** 200DMA **and** breadth > 50% (and VIX not extreme) | 1.0 |
| `risk_off` | Index below 200DMA **and** (breadth < 40% **or** VIX extreme) | 0.0 |
| `neutral` | Otherwise, **and** whenever the benchmark or breadth is unknown | 0.5 |

Unknown inputs collapse to neutral, never risk_on: a missing benchmark must not read
as permission to size up at full risk.

#### How the inputs combine is an open question

Trend and breadth are two different claims about the same market and they routinely
disagree -- as of the latest scan the index sits 2.17% *below* a falling 200DMA while
60.6% of the universe is above its own. `REGIME_POLICY` names the combination rule
instead of burying an opinion in code:

| Policy | Rule | Assumption | On the latest data |
|---|---|---|---|
| **`min`** (default) | Extremes require both legs to **agree**; disagreement degrades to neutral | The stronger leg must not carry the call alone | `neutral`, x0.5 |
| `blend` | Average the per-leg scores, band at 0.25 / 0.75 | Trend and breadth are **substitutable** | `neutral`, x0.5 |
| `veto` | Elementwise min -- any `risk_off` leg forces `risk_off` | Each leg can **independently disqualify** | `risk_off`, **x0.0** |

`min` is min-with-**confirmation**, not an elementwise min -- read as a truth table it
is exactly unanimity. Elementwise min lives in `veto`, and the difference is not
cosmetic: on the latest tape `min` halves the book while `veto` stands it down
entirely.

**This is unresolved and is to be settled by a regime backtest, not by preference.**
Switching policy *relocates* the arbitrariness rather than removing it. `veto` is not
more rigorous for being more conservative -- it is a different untested assumption --
and `blend`'s banding thresholds are unvalidated round numbers, deliberately not
tuned to agree or disagree with the default.

Changing `REGIME_POLICY` **changes position sizes** through `risk_multiplier`. It is
part of `config_hash`, so a scan built under one policy is distinguishable from one
built under another.

#### Reading a neutral call

`/api/regime` and the regime strip expose the raw inputs, each leg's own verdict, and
a `mixed` flag that is true when the legs disagree. Without it, "Neutral" cannot
distinguish *trend and breadth are contradicting each other* from *both are middling*
-- two different markets that produce the same halved book. A halved book should be
legible, not mysterious. In `risk_off` the candidates are still
computed and displayed -- you want to see what is setting up -- but every size reads
zero, and the red regime strip above the table explains why.

Breadth is measured over the **gated** universe, so it describes our own opportunity
set. Names without a valid SMA200 are excluded from both numerator and denominator:
counting them as "below" would drag breadth down every time a batch of recent
listings entered the universe, which is a data artefact, not market weakness.

### Conviction (0-10)

```
2.0 × signals_fired + 3.0 × rs_pctile + 1.5 × (within 3% of 52w high)
  + 1.0 × pead_flag        (always 0 -- no feed)
  − 1.0 × extended_flag    (close > 4 ATR above SMA20)
```

`/api/snapshot` returns the per-term breakdown, so the score can be argued with term
by term rather than taken on faith.

---

## Around the scan

Everything in this section is **context**. None of it is an input to `scan.run()`,
each piece fails independently (the page renders without it and says why), and none
has been tested as a signal.

### Market data from Kite

`cli.py kite-sync` pulls day candles for the NSE universe into `mkt` (migrations
006–008). It adjusts splits and bonuses itself, and runs as step 1 of the daily scan.
`kite-backfill --since` extends series back (to 2019 today). It is insert-only: rows
already stored are never touched.
- **ISINs:** from `data/isin_seed.csv`. A new listing gets a synthetic `KT<token>` key.
- **Review gate** (`kite_data.py`): a session move over 40% sets
  `mkt.instrument.review_reason` and holds the name out until it is checked. These
  are demergers and corporate actions Kite has not adjusted.
- **Pipeline enrichment** (`momentum/pipeline.py`, migration 009): delivery %, NSE
  turnover and the corporate-action feed. Upcoming ex-dates appear as shortlist tags.
- **Login:** `kite-login` does a TOTP login with the tracker's own Kite app and stores
  the token in `momentum.kite_session`.
  - The repo variable `KITE_AUTOLOGIN=on` gates it.
  - `momentum.kite_login_attempt` blocks automated logins after 2 failures per IST
    day; `--force` overrides it. Zerodha locks the account after repeated bad 2FA codes.

### Intraday live scan

`momentum/intraday.py`, `cli.py live-scan`, written to `momentum.live_scan`
(migration 012), served at `/api/live/scan`, drawn by `LiveShortlist.tsx`.
- **When and how:** every ~15 min from 09:30 to 15:30 IST it appends today's bar from
  a Kite `/quote` snapshot to the closed panel and runs `scan.run()` unchanged.
- **Provisional only:** it never writes `scan_run` / `candidate` / `signal_hit`.
- **Choices that change what fires:**
  - Volume is volume *so far*, not projected.
  - A name is held out when Kite's previous close and the stored close differ by
    over `LIVE_BASE_TOL` (8%). The stored close is the last trade and Kite's is NSE's
    official close; they differ by up to 3% on ~64 names a day.
  - Untraded names are left out rather than scanned on yesterday's bar.
- **Refuses stale history:** if `mkt.eod` is missing sessions, the run fails and
  emails instead of stitching today onto a gap (d41904c). Runs from 2026-10-16 to
  10-22 did stitch, and are unreliable.

### Triggers and emails

| Job | Primary (cron-job.org) | GitHub backup |
|---|---|---|
| Kite login | 07:40 IST | 07:45, 08:30 |
| Live scan | */15 09:15–15:45 | hourly at :40, `--skip-if-recent 25` |
| Daily scan (`kite-sync` → `check-fresh` → `recompute-scan` → `factors` → `build-cache` → `whats-new` → `notify-eod`) | 16:30 | 17:15, 19:00 behind `scan-done-today` |
| GDELT news ingest | — | hourly |
| NSDL flows | — | 19:30 weekdays |

`momentum/notify.py` sends these emails:
- the shortlist changed
- the 16:30 list, with a digest of the day's live runs
- *BACKUP RAN*
- *FAILED* / *RECOVERED*, once per outage

The cron-job.org jobs use a fine-grained PAT with access to this repo.

### Bulk and block deals

`momentum/deals.py` reads `bulk_deals` / `block_deals`, which the deals report
pipeline fills.
- **Source:** over PostgREST with the anon key (`DEALS_SUPABASE_URL` / `_KEY`), or
  directly when the connected database holds those tables.
- **Where they show:**
  - chart marks above the volume bars (green buy, red sell, blue both; only the
    first day of a cluster is labelled)
  - a banner for deals in the last 10 sessions, and a deals table under the chart
  - a `DealTag` on shortlist rows for the last `DEALS_RECENT_DAYS` (10)
- **Read-time join:** deals are joined when the page loads (`_with_deals`), not
  cached with the scan, because the deals file is re-checked at 09:30 and 10:30.
- **Lookup key:** use the symbol from `loader.security_meta`. The feature frame has
  no symbol column.

### Factor exposures

`momentum/factors.py` and `cli.py factors` write `momentum.factor_exposure`
(migrations 014, 016). The output is z-scores after Bloomberg TLTS / MAC3:
`(x − cap-weighted mean) ÷ equal-weighted sd` over the gated universe, MAD-clipped,
capped at ±3σ and re-centred.
- **Style factors** (point-in-time, backfilled a year): Beta (Dimson, with a lagged
  market term), Residual Volatility, Volatility, Momentum, Long-Term Reversal,
  Liquidity, Size, Mid Cap.
- **Fundamental factors** (Screener snapshot, so not point-in-time; history from
  2026-10-23):
  - Value = Valuation (B/P, S/P, FCF/P) + Earnings Yield (E/P, EBIT/EV)
  - Dividend Yield, Growth, Profitability, Leverage (blank for lenders)
  - Quality (with the Piotroski F-score)
  - Variability, a proxy: horizon spread of the growth CAGRs plus |ROE − 5y ROE|
- **Idiosyncratic return:** 1D / 1W / 30D / 90D / 180D, net of beta × market and the
  peer group.
- **Where they show:**
  - **Snapshot panel:** three views (`VIEWS`: TLTS Style Summary, PORT MAC3 order,
    all), a TLTS-style text summary at ±0.5σ, a 63-session range band, peer tick and
    percentile, and a 6-month trend.
  - **`/factors`:** ranks the universe. A single-input factor ranks on its raw value,
    because the cap ties the tails.
  - **`/api/factors/tilt`:** the shortlist's average exposure.
- **Not available:** bid-ask spread, forward estimates, and true earnings
  variability.

### News volume and sentiment

`momentum/news.py` stores data in migration 015.
- **Commands:** `news-ingest` (hourly in GHA), `news-aliases`, `news-calibrate`, and
  `news <symbol>`.
- **Source:** GDELT GKG 2.1 English and translated feeds, one zipped file per
  15 minutes, free and unthrottled.
- **Matching:**
  - Organisations are matched to ISINs by **exact** alias equality
    (`data/news_aliases.csv` plus `_manual.csv`), never "contains".
  - Headlines are scanned too, under capitalisation and business-word rules.
  - Every misfire found has a case in `tests/test_news.py`.
- **Output:**
  - Bloomberg-style 30-minute and daily article counts, with positive and negative
    split by tone thresholds (`NEWS_POS_TONE` / `NEWS_NEG_TONE`).
  - **Heat**: today's count ÷ the name's `NEWS_BASELINE_DAYS` (30) daily normal.
  - 7-day **sentiment**: the mean label, in [−1, +1].
- **Endpoints:** `/api/news/{isin}` (Snapshot panel) and `/api/news/board` (shortlist
  news).
- **Limits:**
  - Tone is the article's, not the company's.
  - Times are GDELT processing times.
  - Small caps are thin.

### Markets board

`momentum/macro.py` and `momentum/global_feed.py` serve `/api/macro` and
`/api/macro/intraday`. Display only.
- **From Kite:**
  - NIFTY 50 and SENSEX
  - USD/INR, the CDS near-month future (no spot on Kite)
  - gold, MCX ₹/10 g, plus $/oz via USD/INR (duty-inclusive, so 6–9% above COMEX)
- **Futures roll by calendar** (`roll_days`), never by volume.
- **S&P 500 and ICE Brent:** from CNBC (`.SPX`, `@SP.1`, `@LCO.1`), with Yahoo as
  fallback.
  - The feeds are cross-checked, and a gap over 0.75% is flagged.
  - A feed more than 20 minutes staler is skipped.
  - The last good value is served for 30 minutes, marked stale.
- **No proxies remain.** The MCX WTI and the Mirae S&P ETF were dropped on 10-06
  because they were not what the tiles claimed.

### Options

`momentum/options.py`; `cli.py options` sweeps, `/api/options/*` serves,
`components/OptionsPanel.tsx` and `routes/Options.tsx` draw it; migration 017.
- **Data:** Kite's NFO instrument dump and `/quote` for spot, every future and every
  option of the near and the next monthly expiry (for an index: this week's expiry and
  the month). The EOD sweep is every strike (~33k keys, ~95 s); the intraday refresh
  with the live scan is strikes within 15% of spot. Stored per (session, name) in
  `momentum.option_daily` (two years, for the IV percentile) and per strike in
  `momentum.option_strike` (five sessions, for yesterday's OI and hedge pricing).
- **Maths:** Black-76 on the forward (the matching future, else the put-call-parity
  forward, else spot carried), IV by bisection; ATM IV interpolated at the forward;
  25-delta risk reversal interpolated on delta; max pain by prefix sums; the
  build-up quadrant from price and total futures OI against the last stored session;
  the term structure split into a base vol plus one jump, flagged as an event when the
  jump is at least 2% and explains a third of the near expiry's variance.
- **Quality gates:** a leg gets a price only from a live book or a trade today; an
  expiry whose ATM call and put IV disagree by more than six vol points is `thin` and
  kept out of the term structure. Kite's `/quote` 400s past ~13 KB of query string,
  so batches are cut by bytes as well as by the 500-instrument count.
- **On the chart** (`options.chart_block()` inside `/api/history`): stepped put wall,
  call wall and max pain overlays (one `walls` chip), the ±1σ expected-move cone from
  the last bar to expiry (`cone`; the next month when the near expiry is within two
  days), build-up dots under the bars, event squares on the first flagged session, an
  `iv` pane (ATM IV vs 20-session realised) and a `fut_oi` pane (session OI change
  coloured by build-up). The chips are declared in the series registry like the SMAs;
  `PriceChart` knows only that `walls` and `cone` are composite. Today's row joins the
  chart once today's bar exists (after the 16:30 Kite sync), so intraday the overlays
  lag a session and the live panel covers today.
- **Positioning by strike** (`components/OiProfile.tsx`, after Vtrender's Spectrum):
  put and call OI per strike facing each other, the session's change as an inner bar,
  net OI, and a gamma density, OI × Black-76 gamma × F²/100 (rupee delta per 1% move),
  with its peak and its lean above or below spot. Our construction; Vtrender publishes
  no formula. Smart-candlestick markers (initial balance, absorption, exhaustion) need
  tick data and are not attempted.
- **Not done:** dealer gamma (no dealer data on NSE), the F&O ban list, intraday OI
  history (Kite carries none), option turnover (NSE's is notional, 35x premium).

### Sentiment

`components/SentimentPanel.tsx`, on the dashboard under the Options read. No backend:
it reads `/api/options/board`, `/api/regime` and `/api/news/board`. Seven inputs, each
with its number and a band (fear / balanced / confidence): NIFTY put/call OI (>1.2
put-heavy, <0.7 call-heavy), NIFTY 25δ skew (>+3 pts puts bid, <−1 calls bid), India
VIX by the regime's own bands, futures build-up breadth across F&O stocks (>60% long
build-ups confident, <40% fearful), median stock IV percentile (>80th / <20th), events
priced on the shortlist (listed, not leaned), and the shortlist's 7-day GDELT tone
(±0.2). The headline counts the leans; it is words, not a number, and nothing here is
a scan input. The bands are desk round numbers, not fitted.

### Arbitrage

`momentum/arbitrage.py` serves `/api/arbitrage`; `routes/Arbitrage.tsx` draws it.
- **Data:** live Kite quotes for every NSE future and its underlying. It polls every
  5 s while NSE is open and every 60 s otherwise, and keeps no history.
- **Trades:**
  - cash & carry and reverse carry, at basis × 365 ÷ days
  - calendars: implied forward carry, and the kink against the near carry
- **Edge:** `(executable basis − round-trip cost) × 365 ÷ days − hurdle`.
- **Pricing:**
  - Executable prices cross both spreads.
  - Last-trade rows are marked non-executable and sort after executable ones.
- **Default costs:** statutory, ~27 bp for C&C and ~10.7 bp for a calendar.
- **Not modelled:** dividends, the F&O ban list, margin and brokerage.

---

## API

All JSON behind the session cookie (`mt_session`, `app/login.py`); SPA routes
303-redirect to `/login`. Verified universe only, corporate-action-**adjusted**
prices, dates in `Asia/Kolkata`, gzip-compressed.

| Route | Returns |
|---|---|
| `GET /api/health` | data reachability, scan freshness, sector-map size, running commit |
| `GET /api/regime` | state, multiplier, index vs 200DMA, breadth, VIX (null + status) |
| `GET /api/scan?limit=` | ranked candidates (with `deals` and `corp_upcoming` joined at read time), funnel counts, prospective-risk footer |
| `GET /api/snapshot/{isin}` | metrics, sizing, conviction breakdown, per-cell fired/not-fired **with reasons**, factor block |
| `GET /api/history/{isin}?from=&to=` | bars, overlays, panes, price lines, markers, **S/R zones**, **trendlines and chart patterns**, **deals**, volume meta -- everything the chart draws |
| `GET /api/whats-new` | new names, drops and time on list since the previous scan |
| `GET /api/sectors` | sector ranking for the scanned date |
| `GET /api/trending-sectors?level=` | per-sector median % change 1D/1W/1M, adv/dec split, named movers. `level` = broad \| sector \| industry \| basic (12 / 22 / 58 / 184 buckets) |
| `GET /api/flows`, `/api/flows/{sector}` | NSDL FPI sector flows and one sector's history |
| `GET /api/recent?days=&view=` | the trailing N trading sessions of shortlists, per-name appearance counts and streaks. `view=summary` drops the session grid and the full name list |
| `GET /api/factors` | every gated name's exposures for the Factors screen |
| `GET /api/factors/tilt` | the shortlist's average exposure per factor, with history |
| `GET /api/news/{isin}?days=` | binned article counts, pos/neg split, heat, sentiment, headlines |
| `GET /api/news/board` | shortlist news: 24h count, heat, split, 7d sentiment, latest headline |
| `GET /api/live/status`, `/api/live/quotes?symbols=` | Kite session state; live quotes for chart bars |
| `GET /api/live/scan` | newest intraday run plus the day's entry/exit timeline |
| `GET /api/macro`, `/api/macro/intraday` | the Markets board |
| `GET /api/arbitrage` | carry and calendar tables over every NSE future |
| `GET /api/options/board` | the stored options sweep: every F&O underlying's IV, move, skew, PCR, pain, build-up, event read |
| `GET /api/options/{name}` | one underlying's live chain (near and next expiry, every strike) with OI change vs the last stored session |
| `GET /api/options/hedge?index=NIFTY` | an ATM and a 5% OTM index put under the beta-weighted shortlist |
| `POST /api/live/session` | store a Kite session (operator use) |

**Empty state is an answer, not an error.** With no scan computed, `/api/scan`
returns `200` with an empty list, `scan_available: false`, and the command to fix it.
A 404 would send you hunting for a bug when the answer is "not yet run".

**Indicators are computed in the backend only.** If the frontend recomputed SMA200,
the chart line and the metrics panel could drift apart -- and the one that matters is
the one the signal actually used.

---

## The chart

**Four ways to draw price.** Candles (default) carry four numbers per bar and are what
a breakout is actually read from. Line is closes only — least ink, best for the shape
of a trend, the same reason the shortlist's sparkline is a line rather than 60 tiny
candles. Area is Line with the region beneath filled. Bars are OHLC without the body
fill.

**The control bar is four labelled rows**, not one wrap of identical chips: *Chart* and
*Panes*, *Overlays*, and *Shapes* (S/R zones, trendlines, patterns, then every S/R
level individually). Nothing previously distinguished "SMA 20" from "Patterns" from a
price level, so finding a control meant reading every label; grouping means reading one
row.

**Defaults are a deliberately short list.** The chart used to open with five overlays,
six S/R lines, entry, stop, 52w high and three indicator panes at once. What survives
by default is the minimum that answers *is this trending and is it breaking out* — a
fast and a slow average, the S/R zones, volume and RSI. SMA 100, both Donchian bands
and MACD are one click away. A default is a claim about what most people need most of
the time, not about what is useful.

**Overlay series carry no axis label.** `lastValueVisible: false` suppresses the value,
but a series with a `title` still gets a title label on the price axis — which is why
the right edge used to carry `SMA 20`, `SMA 100`, `SMA 200`, `Donchian 55 hi` and
`Donchian 55 lo` stacked over the prices being read. The names live in the hover
legend, with live values, which is both more legible and more useful than a static
label pinned at the last bar.

## Design system

Everything visual resolves to a token in `frontend/src/index.css`; **no rule outside
that block contains a raw colour, radius or duration**, and a test fails if one does.
Two themes, both first-class, applied before React mounts so there is no flash on
load. GSAP drives motion from the same tokens as the CSS.

**[DESIGN.md](DESIGN.md) is the argument behind it.** The short version:

* **Contrast is tested, not eyeballed.** `tests/test_design_tokens.py` parses the
  tokens, resolves the `var()` indirection, and computes WCAG ratios for every
  text-on-surface pair in both themes — 4.5:1 body, 3:1 secondary and state. It also
  checks up/down candles differ in *luminance*, not just hue.
* **Colour is reserved for state**, and state is never signalled by colour alone.
* **Canvas needs a bridge.** A `<canvas>` cannot read a CSS variable, so both charts
  had their own dark-tuned palettes. `lib/theme.ts::chartPalette()` reads the
  `--chart-*` tokens at render time; a theme flip dispatches `mt:theme` and both
  canvases rebuild.
* **Reduced motion is an exit, not a setting.** Every helper applies the end state
  immediately — the failure mode of animating opacity is a permanently invisible app.
* **Budget:** entry chunk under 100 KB gzipped, enforced by a test.

## Frontend

React + Vite + TypeScript, `lightweight-charts` **v5.2.1**, no other runtime deps.

Three routes: `/` (regime strip, trending sectors, sectoral liquidity, "seen before"
strip, sortable shortlist, risk footer), `/history` (the two-week repeats table and
session grid) and `/snapshot/:isin` (candles + volume + RSI + ADX in four panes, SMA and Donchian
overlays, entry/stop/52w-high price lines, signal and corporate-action markers,
metrics panel).

v5's series API differs from v4 and the differences bite:

* `chart.addSeries(CandlestickSeries, options, paneIndex)` -- `addCandlestickSeries()` is gone
* `createSeriesMarkers(series, markers)` -- `series.setMarkers()` is gone. The
  explicit `<Time>` generic is required; inferring it through a `Parameters<>` cast
  collapses `HorzScaleItem` to `unknown` and the series stops matching
* Panes come from the third `addSeries` argument (0 price, 1 volume, 2 RSI, 3 ADX)
* RSI and ADX panes pin their scale to 0-100 via `autoscaleInfoProvider`; autoscaled,
  a 45-55 RSI range looks like a violent swing

Corporate-action markers exist because the chart is on **adjusted** prices: a split
shows no jump, which is correct but hides that anything happened.

---

## Local run

| Script | Mode | URL |
|---|---|---|
| `start.bat` | Single process. `vite build`, then FastAPI serves `dist/` **and** `/api` | **http://localhost:8000** |
| `dev.bat` | Two processes. uvicorn `:8000` with `--reload`, vite `:5173` proxying `/api` | **http://localhost:5173** |

Binds `127.0.0.1` by default. Two traps on this workstation:
- **`HOST`:** `.env` sets `HOST=0.0.0.0`, and `/api/login` refuses cleartext
  passwords off loopback (403). Set `HOST=127.0.0.1` for a local run.
- **`DATABASE_URL`:** the portable Postgres (`cd /z/nse_eod_pipeline && ./pg.sh
  start`) listens on `127.0.0.1:5434`. It moved off 5433 on 2026-11-10 because
  WIZER's Postgres also used 5433 and whichever started first took the port.

Log in with an account from `auth_users.json` (`cli.py users add/list/remove`).
Tests mint a signed cookie with `auth.issue_session` instead of stubbing the
middleware.

The SPA fallback serves `index.html` for unmatched non-`/api` paths so
`/snapshot/<isin>` survives a hard refresh. It explicitly refuses `/api/*`, because
returning HTML with a 200 for a typo'd API call would have the frontend
`JSON.parse` a web page.

---

## Configuration

Everything is `.env`; see `.env.example` for the annotated list. The signal
thresholds are config rather than constants on purpose -- a threshold buried in a
module is a threshold nobody revisits.

Two settings are policy rather than tuning, and both are documented at their
definition with the open question stated plainly:

* **`REGIME_POLICY`** (`min` | `blend` | `veto`) -- how trend and breadth combine.
  Unresolved; changes position sizes. See the regime section above.
* **`BENCHMARK_IS_PROXY`** -- whether the benchmark is an ETF stand-in for the index.

`momentum.scan_run.config_hash` fingerprints every value that changes a scan's
output -- including both of the above -- so a cached scan can be told apart from one
built under different thresholds.
Retuning a threshold without recomputing otherwise leaves stale numbers on screen
looking current.

---

## Commands

| Command | Purpose |
|---|---|
| `momentum migrate` | apply every migration (idempotent). **Not against the local DB**: 003 recreates `gold`/`silver`/`bronze` as cloud serving views |
| `momentum doctor` | config, connection, the read-only guarantee, scan freshness, FPI period freshness |
| `momentum load-sectors [--path]` | load the sector classification, resolved to ISIN |
| `momentum load-flows [--path]` | NSDL FPI sector flows + market DII into `momentum` |
| `momentum kite-login [--force]` | TOTP login, token into `momentum.kite_session` (2-failure daily breaker) |
| `momentum kite-sync [--full]` | refresh `mkt` from Kite day candles |
| `momentum kite-backfill --since` | extend every series back; insert-only |
| `momentum check-fresh` | freshness gate for the nightly job (exit 2 = do not rebuild) |
| `momentum recompute-scan [--date] [--dry-run]` | rebuild and persist a scan |
| `momentum factors` | factor exposures for the latest session |
| `momentum build-cache` / `cache-status` | precompute dashboard payloads into `momentum.api_cache` |
| `momentum whats-new` | new names, drops and time on list since the previous scan |
| `momentum live-scan` | intraday re-scan on Kite's forming bar into `momentum.live_scan` |
| `momentum scan-done-today` | exit 0 if today's official scan is stored (backup gating) |
| `momentum notify-eod` | email the 16:30 result with the day's live-run digest |
| `momentum news-ingest` / `news-aliases` / `news-calibrate` / `news <sym>` | GDELT ingest, alias table rebuild, tone thresholds, one name's summary |
| `momentum publish` / `publish-status` | push the serving slice to the cloud (`PUBLISH_DSN`) |
| `momentum users add/list/remove/export/check` | manage `auth_users.json` |
| `momentum serve [--host --port]` | run the web app |

## Tests

```bat
.venv\Scripts\python -m pytest -q
```

Indicators against hand-computed values · sizing arithmetic and every refusal · each
signal condition isolated on a hand-built series · a golden scan over a 6-security
synthetic universe · API shape and the verification gate at the boundary · sector-trend
WCAG contrast for every text-on-surface pair in both themes, that no raw colour
escapes the token block and that every motion helper honours reduced motion · the
built bundle against its size budget · sector-trend
anchoring, exclusions, the not-an-index claim and that the four taxonomy levels stay
in the declared order · S/R pivots against hand-built series, the no-lookahead rule and
the zone-width bound · every chart pattern against a series whose answer is known by
construction, including that a double top breaking upward is invalidated rather than
confirmed · the two-week window's denominator
and the streak-breaks-on-a-gap rule · the FPI staleness verdict at chosen dates on
NSDL's calendar · the VIX band against the threshold that gates `risk_on`.

> **Note:** the API and read-only tests run against the live pipeline DB. Do not run
> them while the pipeline's own integration suite is running -- it rebuilds
> `gold.eod_adjusted`, so the table is briefly empty and these tests fail on missing
> data rather than on anything in this app.

## Schema

```
momentum.sector_map   isin PK -> broad_sector/sector/industry, match_score, confidence
momentum.scan_run     trade_date PK -> regime, funnel counts, config_hash, status
momentum.candidate    (trade_date, isin) PK -> rank, RS, signals[], sizing, conviction
momentum.signal_hit   (trade_date, isin, signal_name) PK -> fired, levels, meta jsonb
momentum.sector_flow / market_flow   NSDL FPI sector and market-wide flows (002)
momentum.api_cache        precomputed dashboard payloads (004)
momentum.kite_session     daily Kite token + API key (005, 010, 011)
mkt.instrument / eod / index_daily / adjustment_event / sync_run
                          Kite-sourced panel; review gate on instrument (006-008, 013)
mkt.tradeable_universe / security_quality / security_master / trading_calendar
                          views the scan reads, with pipeline enrichment (006-009)
momentum.live_scan        intraday provisional runs (012)
momentum.kite_login_attempt  automated-login breaker (012)
momentum.factor_exposure / factor_detail / factor_run
                          f_* exposures, raw inputs, run log (014; 016 adds valuation,
                          earnings_yield, variability)
momentum.news_article / news_file   GDELT articles matched to ISINs, ingest state (015)
```

`candidate` carries `CHECK (quality_status = 'verified')`: the gate is a database
constraint as well as a query, so an unverified row cannot be persisted even by a bug.

---

## Attribution

Charts by [TradingView](https://www.tradingview.com/) — TradingView Lightweight
Charts™, Copyright (c) 2026 TradingView, Inc., licensed under the
[Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0). The notice is
rendered in the app footer on every page, as the licence requires. The text is taken
verbatim from the licence header in the distributed bundle
(`dist/lightweight-charts.production.mjs`); the npm package ships no separate
`NOTICE` file.

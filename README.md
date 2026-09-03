# Momentum tracker

A local daily momentum scanner over the **nse-eod** corporate-action-adjusted gold
panel. Three surfaces: a regime + shortlist dashboard, and a per-name technical
snapshot charted with TradingView Lightweight Charts v5.

Runs at **http://localhost:8000**.

```
Z:\nse_eod_pipeline   (the data pipeline -- this app never writes to it)
Z:\momentum_tracker   (this app -- reads the pipeline, writes only `momentum`)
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

**Is:** a live end-of-day scanner and viewer. It reads the latest session in the
pipeline's gold panel, ranks the verified and liquid universe, evaluates five timing
cells, sizes each candidate off 1R, and charts any verified name.

**Is not:** a backtester, an order router, an intraday system, or a position book.
There is no auth and no multi-user support. Entries are **next-open references** --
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

## API

All JSON, verified universe only, corporate-action-**adjusted** prices, dates in
`Asia/Kolkata`.

| Route | Returns |
|---|---|
| `GET /api/health` | pipeline reachability, scan freshness, sector-map size |
| `GET /api/regime` | state, multiplier, index vs 200DMA, breadth, VIX (null + status) |
| `GET /api/scan?limit=` | ranked candidates, funnel counts, prospective-risk footer |
| `GET /api/snapshot/{isin}` | metrics, sizing, conviction breakdown, per-cell fired/not-fired **with reasons** |
| `GET /api/history/{isin}?from=&to=` | bars, overlays, panes, price lines, markers -- everything the chart draws |
| `GET /api/sectors` | sector ranking for the scanned date |

**Empty state is an answer, not an error.** With no scan computed, `/api/scan`
returns `200` with an empty list, `scan_available: false`, and the command to fix it.
A 404 would send you hunting for a bug when the answer is "not yet run".

**Indicators are computed in the backend only.** If the frontend recomputed SMA200,
the chart line and the metrics panel could drift apart -- and the one that matters is
the one the signal actually used.

---

## Frontend

React + Vite + TypeScript, `lightweight-charts` **v5.2.1**, no other runtime deps.

Two routes: `/` (regime strip, sortable shortlist, risk footer) and
`/snapshot/:isin` (candles + volume + RSI + ADX in four panes, SMA and Donchian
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

Binds `127.0.0.1` by default. **`HOST=0.0.0.0`** in `.env` exposes it to other
devices — over Tailscale, for instance. There is no authentication (explicitly out of
scope), so only widen the bind on a network you control.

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
| `momentum migrate` | create the `momentum` schema (idempotent) |
| `momentum doctor` | config, connection, the read-only guarantee, scan freshness |
| `momentum load-sectors [--path]` | load the sector classification, resolved to ISIN |
| `momentum recompute-scan [--date] [--dry-run]` | rebuild and persist a scan |
| `momentum serve [--host --port]` | run the web app |

## Tests

```bat
.venv\Scripts\python -m pytest -q
```

Indicators against hand-computed values · sizing arithmetic and every refusal · each
signal condition isolated on a hand-built series · a golden scan over a 6-security
synthetic universe · API shape and the verification gate at the boundary.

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

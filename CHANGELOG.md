# Changelog

User-facing changes to the momentum tracker, newest first. Commit messages carry
the implementation detail; this file says what changed for the person using it.

## 2026-11-12 (evening) — Sentiment panel, and the guide and README brought up to date

**Sentiment**, on the dashboard under the Options read: NIFTY put/call OI, NIFTY
25δ skew, India VIX by the regime's bands, futures build-up breadth across F&O stocks,
median stock IV percentile, events priced on the shortlist, and the shortlist's 7-day
news tone. Each with its number and a fear / balanced / confidence band; the headline
counts the leans in words. Not a score, not a scan input, and the bands are desk round
numbers rather than fitted. Inputs that need history say so until it exists.

The Guide gains an Options "On the chart" and "Positioning by strike" explanation and a
Sentiment section below Options; the README's Options and Sentiment sections match.

## 2026-11-12 (later) — The option chain on the chart, the way deals are

**Six things drawn through time on the Snapshot chart**, from the stored sweep:
- **OI walls & max pain** as stepped dashed lines that jump when the defended strike
  moves (one chip, three lines).
- **Expected-move cone**: the ±1σ band the chain prices from the last bar to expiry,
  √t-shaped, so the stop and the 52-week high can be read against it. Today's live
  candle sits inside it.
- **Build-up dots** under each bar: green long build-up, red short build-up, amber
  short covering, grey long unwinding.
- **Event squares** on the first session the term structure priced a jump.
- **Implied vs realised vol** pane: ATM IV against 20-session realised, annualised.
- **Futures OI change** pane, coloured by the session's build-up (off by default).
- The bar tooltip carries the chain's numbers for that session.

**Positioning by strike**, after Vtrender's Spectrum, under the chart: put and call OI
per strike facing each other, the session's change as an inner bar, net OI, and a
gamma-density column (OI × Black-76 gamma × F²/100: the rupee delta hedgers must
trade per 1% move) with its peak and its lean above or below spot. Our construction,
labelled as such; Vtrender publishes no formula.

What was checked and not reproduced: Vtrender's smart candlesticks (initial-balance
bars, absorption and exhaustion markers, micro volume profile) need tick data, and
there is none here.

## 2026-11-12 — Options: implied vol, expected move, skew and open interest

**An Options panel on every Snapshot**, live from Kite, in the manner of Sensibull's
chain read for a momentum trade:
- **Stop vs option sigma.** The trade's stop distance in one-day implied sigmas. Under
  1.0 the stop sits inside one ordinary day's priced move. Red when it does.
- **ATM IV with its percentile** against the name's own history (fills in after 20
  stored sessions), the **expected move** to expiry with the straddle's own price,
  **25-delta skew**, **PCR**, **max pain** and the **OI walls**, which are also drawn
  dashed on the price chart.
- **Futures OI build-up**: long build-up, short build-up, short covering or long
  unwinding, from price and total futures OI against the last stored session.
- **Event priced**: the near and next expiry split into a flat vol plus one jump. A
  flagged name has a results print or similar priced before its near expiry, which
  this database could not know any other way.
- The full chain, both expiries, with IV and delta per strike, OI bars in the cells
  and OI change. A strike with no book and no trade today is greyed and gets no IV.

**An Options page** (`/options`) ranking every F&O stock on the stored sweep: IV and
percentile, move, skew, PCR, max pain vs spot, build-up, futures OI change, basis and
the event read, filterable to the shortlist or to events, sortable, with each row
opening its live chain. Index cards give the priced move for the week and the month.
A hedge card prices an ATM and a 5% OTM NIFTY put under the beta-weighted shortlist.

**An Options read on the dashboard**: the index move, how the shortlist's futures OI
is being built, events priced on the list, and the cost of the put.

**Behind it:** `momentum options` sweeps every chain (~33k quotes, about 95 s) after
the daily Kite sync and refreshes strikes near the money every 15 minutes with the
live scan; migration 017. IV is Black-76 on the forward (the matching future, else
the put-call-parity forward, since NSE's weekly index options have no weekly future).

## 2026-11-10 — Factor panel in Bloomberg's layout, and a guide that covers everything

**Three views on the Snapshot factor panel.** *Style Summary* and *PORT MAC3* list
the factors in Bloomberg TLTS's own order, so the page can be read against a terminal
screen line by line. *All factors* is the full grouped set. The page remembers your
choice.
- **A written summary** above the two Bloomberg views, as TLTS gives it. It names the
  factors at least 0.5σ above or below the market, and those unusual against the
  stock's own last three months.
- **Three-month range** under each bar, a thin band with the median notched
  (TLTS's Exposure History box).
- **Three new factors:** **Valuation** (B/P, S/P, FCF/P), **Earnings Yield** (E/P,
  EBIT/EV) and **Variability**. They were only the two halves of Value before, and
  Value is now their combination.
  - Variability is a proxy: how much 3-, 5- and 10-year growth disagree, plus ROE
    against its 5-year mean. The data has no year-by-year history.
  - Bloomberg standardises against its own universe, so compare ranks and signs
    with the terminal, not decimals.

**The Guide (`/guide`) is up to date.** New sections:
- Intraday live scan and emails
- Measuring a move
- Bulk and block deals
- Factor exposures
- News volume and sentiment
- Markets board
- Arbitrage

These were rewritten for the Kite data source and the current schedule:
- the volume pane (√ / log / linear, spikes at 4×)
- what the app does not do
- the daily routine

## 2026-10-31 — Arbitrage screen: cash & carry and calendar spreads

**New sidebar item *Arbitrage* (`/arbitrage`)**, the one live screen. It reads Kite
quotes for every NSE future (near, next and far month) and its underlying. It
refreshes every 5 seconds while NSE is open and every 60 seconds after the close, and
keeps no history.

- **Cash & carry** (long stock, short future) and **reverse carry** (short stock,
  long future). Ranked by edge, net of costs and your hurdle rate:
  `(basis − round-trip cost) × 365 ÷ days − hurdle`.
- **Calendars:** far month against near. The implied forward carry, and the
  **kink** between it and the near-month carry, mark the far leg rich (sell the
  calendar) or cheap (buy it).
- **Executable vs last price.** Each row is priced crossing both spreads (sell the
  future at its bid, buy the stock at its ask) where both books have quotes.
  Otherwise it falls back to last trades and is marked non-executable. Executable
  rows sort first while the market is open.
- **Costs:** statutory, without brokerage. About 27 bp per round trip for cash &
  carry and 10.7 bp for a calendar. Hover the inputs for the breakdown. The hurdle
  defaults to 6.5%.
  - Cost, hurdle, segment, minimum OI and the executable-only switch re-rank the
    page without fetching new quotes.
- **KPIs, index term structures, and a carry map.** The map plots near carry
  against forward carry, with the hurdle line drawn. *RV z* shows how rich a name's
  carry is against the market median.
- **Not modelled:** dividends (an ex-date before expiry understates carry), the F&O
  ban list, margin and brokerage. Stock futures settle physically.
- On a closed-market day the ±30% extremes are almost all stale last trades on thin
  futures. Treat last-price rows with suspicion.

## 2026-10-24 — News volume and sentiment (GDELT)

**News panel on every Snapshot**, after Bloomberg's News Publication Count and
Positive / Negative Sentiment Count. The top pane shows articles naming the company
per 30-minute bin over the last 7 days, under the close. A *30D · daily* view does
the same per day. The lower pane shows positive stories above the line and negative
below. Under it is the headline list, newest first, one row per distinct title, each
marked + / − / · and linked to the article. The stats line gives today's count,
7 days, the name's normal daily count, **heat** (today against its 30-day normal)
and the 7-day **sentiment**: the mean story label, from −1 to +1.

**Shortlist news** (dashboard, under the factor tilt): each shortlisted name's
articles in the last 24 hours, heat, positive / negative split, 7-day sentiment and
latest headline, sorted by heat.

Where it comes from, and where it differs from Bloomberg:
- **GDELT's Global Knowledge Graph**, English plus machine-translated regional
  press, refreshed hourly. Article organisations and headlines are matched to
  companies through `data/news_aliases.csv`.
- **Tone is the article's, not the company's.** A negative story that names a
  company in passing counts as negative for it.
- **Times are when GDELT processed the story**, usually within half an hour of
  publication.
- **Small caps are thin.** Most shortlisted small caps get no GDELT coverage on most
  days. The panel says so instead of showing an empty chart.

## 2026-10-23 — Factor screen, shortlist tilt, a tidier chart, fast SMAs

**Factor screen** (new sidebar item *Factors*, `/factors`): every name in the gated
universe ranked by any of the 19 factors. It opens on **Long-Term Reversal**, with a
distribution chart (today's shortlist ticked under the axis), the highest and lowest
15, and a sortable, filterable table (sector, shortlist only, symbol). Factors with a
single raw input are ranked by it, because the ±3σ clip ties the tails: eight names
sat at exactly +3.04σ on Long-Term Reversal.

**Shortlist factor tilt** (dashboard, under the shortlist): the list's average exposure
to each factor against the market at 0, with its recent trend. It shows what the list
holds besides momentum. On 22 Oct the ten names averaged −2.5σ Size, so it was a
small-cap list. Click a factor to rank the universe by it.

**One year of factor history.** The price factors (Beta, Residual Vol, Volatility,
Momentum, Long-Term Reversal, Liquidity, Size, Midcap and the idiosyncratic returns)
were backfilled for 250 sessions, so the 6-month trend lines are filled in. The
statement factors (Value, Growth, Profitability, Leverage, Quality, Dividend Yield)
start today, because the Screener data is a current snapshot. Size in the backfill
uses today's share count at each day's price.

**Snapshot factor panel** redrawn: one line per factor, with the raw input beside the
name, and guides at ±1σ and ±2σ.

**Price chart:**
- **SMA 5** and **SMA 10** overlays, off by default. Click the chips to switch them on.
- The price scale now fits the candles. Before, a long trendline or pattern line
  (₹400 to ₹3,700 on a ₹2,500 stock) squeezed the candles into a strip.
- S/R zones no longer stack labels on the price axis; they're named in the Shapes
  chips and the table. Entry, stop and 52-week high keep their labels.
- Dividend marks keep their dot but drop the text. Every dividend is listed in the
  corporate-actions table.

**Faster pages:** responses are now gzip-compressed. Chart and screen data shrink to
about a quarter of their size.

## 2026-10-23 — Live scan refuses to run on stale prices

**What changed:** if the stored daily prices are missing sessions (for example after a
failed kite-sync), the intraday live scan now **fails and emails** instead of building
a list. Before, it put today's price straight onto the last stored close, so a
week-long gap counted as one session in every signal, and names that had simply moved
were held out as "corporate actions". That happened from 2026-10-16 to 10-22, and
those runs still reported success. Treat live lists from those days as unreliable.

## 2026-10-22 — Factor exposures on every Snapshot page

**Where:** a new *Factor exposures* panel under the metrics on the Snapshot page
(`frontend/src/components/FactorPanel.tsx`), computed daily by `cli.py factors`
(`momentum/factors.py`, migration `014_factor_exposure.sql`).

**What it shows:** 19 exposures after Bloomberg TLTS / MAC3, each a z-score (σ) against
the scan's gated universe, where 0 = the market-cap-weighted average stock:

- **Style** (from prices, point-in-time): Beta, Residual Vol, Volatility, Momentum,
  Long-Term Reversal, Liquidity
- **Fundamental** (Screener snapshot): Size, Midcap, Value, Dividend Yield, Growth,
  Profitability, Leverage, Quality
- **Idiosyncratic return** over 1D / 1W / 30D / 90D / 180D, net of the market and the
  stock's peer group, with the stock-specific % move

Each row has a bar on a fixed ±3σ axis and a tick for the cap-weighted average of the
stock's industry peers, plus the peer value, the stock's percentile among peers, and a
6-month trend. Hovering a row gives the definition and the raw input (β, P/B, ROE...).

**Notes:**
- Betas are against NIFTY 500 with a one-day-lag (Dimson) term, because many Indian small
  caps trade non-synchronously.
- Not available from this data, and so absent: the bid-ask spread (Liquidity), forward
  estimates (Value, Growth), and five-year earnings variability (Quality uses the
  Piotroski F-score instead). Leverage is blank for lenders.
- Long-Term Reversal stays blank until `mkt.eod` holds five years of prices.
- Names outside the gated universe say "not computed" instead of showing zeros.

## 2026-10-10 — Drag-to-measure returns on the price chart

**Where:** the price chart on every Snapshot page and in expanded shortlist rows
(`frontend/src/components/PriceChart.tsx`, styles in `frontend/src/index.css`).

**What it does:** press on any session and drag to another. The chart shades the
span and draws a line between the two closes. A box shows:

- return, close to close, in % and ₹ (always earlier → later, whichever way you drag)
- both dates and both closes
- sessions and calendar days between them
- the highest high and lowest low inside the span
- the worst peak-to-trough fall in closes inside the span (max drawdown)

The measurement stays pinned after you release and follows the chart when you
zoom or pan. Click anywhere on the chart or press **Esc** to clear it.

**Changed behaviour:** a plain drag used to pan the chart. Panning is now
**Shift+drag**. The mouse wheel zoom/scroll and the axis drags still work as before.
The hint line above the chart says this.

**Notes:**
- Prices are the chart's own adjusted series: splits and bonuses are adjusted,
  dividends are not, so the figure is a price return, not a total return.
- Today's live Kite bar counts as a session, at its last traded price.
- Touch devices are unchanged: a drag still pans there.

## 2026-10-05 / 06 — Markets board

**New sidebar item *Markets* (`/markets`)**: NIFTY 50, SENSEX, USD/INR, gold, the
S&P 500 and Brent, live, each with an intraday chart.
- **Tile sources:**
  - NIFTY, SENSEX, USD/INR (the near-month NSE currency future; Kite has no spot)
    and gold (MCX, ₹/10 g, plus $/oz at live USD/INR, duty-inclusive) come from Kite.
  - The **S&P 500** is the real index from CNBC, with Yahoo as fallback, plus the
    CME E-mini as a live second line.
  - **Brent** is ICE Brent from the same two feeds. MCX crude is WTI, about $11
    below Brent, and was dropped on 10-06.
- **Feed checks:** the two outside feeds are cross-checked, and a gap over 0.75% is
  flagged. If both fail, the last good price shows for up to 30 minutes, marked
  stale.

## 2026-09-29 — Intraday live scan and operator emails

**Intraday section on the dashboard.** Every 15 minutes from 09:30 to 15:30 IST the
end-of-day scan is re-run on Kite's forming bar. The result is a provisional
shortlist: what tonight's scan would say if the session closed here.
- **What the section shows:** the newest run, and a timeline of names entering and
  leaving the list.
- **Not the official list:** the 16:30 scan on closed bars still is.
- **Volume is volume so far**, so volume-confirmed triggers fire later in the day
  than at the close.
- **Held out:** names with a corporate action going ex today, or not yet traded.

**Emails** to the operator:
- the shortlist changed
- the 16:30 list, with a digest of the day's live runs
- BACKUP RAN
- FAILED / RECOVERED, once per outage

The scheduled jobs now start from cron-job.org. GitHub's schedules are backups.

## 2026-09-28 — Own market data from Kite, bulk and block deals, uncapped volume

**Prices come from Kite**, stored in the tracker's own tables. The tracker no
longer depends on the nse-eod pipeline.
- **Kite login:** an automated TOTP login runs each morning. It is gated so that a
  bad 2FA code cannot lock the account.
- **Pipeline detail:** the pipeline's tables still add delivery %, NSE turnover and
  the corporate-action feed where they exist.
- **Review gate:** a name that moves more than 40% in a session is held for review
  (demergers such as RAYMOND and ABFRL).

**Bulk and block deals** come from the daily deals report.
- **On the chart:** they are marked above the volume bars, green for a buy, red for
  a sell and blue for both. A banner names recent deals, and a table lists every
  deal.
- **On the shortlist:** a row tag such as `BULK ▲ 11-04` marks any deal in the last
  10 days.

**Volume pane** is no longer capped and clipped.
- **Scale:** √ by default, with Log and Linear.
- **Spikes:** bars at 4× the 20-day median are amber.
- **Hover:** shares, the multiple of the median, delivery %, turnover and that
  day's deals.

**Pattern engine and live quotes.** The pattern engine finds trendlines and chart
shapes. Today's chart bar is the live Kite quote.

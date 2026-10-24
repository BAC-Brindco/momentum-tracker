# Changelog

User-facing changes to the momentum tracker, newest first. Commit messages carry
the implementation detail; this file says what changed for the person using it.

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

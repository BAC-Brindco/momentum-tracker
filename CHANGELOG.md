# Changelog

User-facing changes to the momentum tracker, newest first. Commit messages carry
the implementation detail; this file says what changed for the person using it.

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

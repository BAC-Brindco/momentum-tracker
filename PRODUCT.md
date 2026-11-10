# Momentum Tracker — product context

> Written by `/impeccable init`. No human interview was possible in-session, so the
> facts below are drawn from the codebase, the README and the design brief, and every
> inference is **labelled as an assumption** rather than presented as fact.

## What it is

An internal end-of-day momentum and swing scanner for a single trading desk. It runs
over NSE equities, using split- and bonus-adjusted prices from Kite Connect stored
in the tracker's own tables.

It ranks the verified, liquid universe on relative strength, checks each strong name
for a timing trigger, sizes what fires off a fixed rupee risk, and charts any of it.

Around that core sit context layers. None of them feeds the shortlist:
- **an intraday live scan:** the same rules on today's forming bar, with operator
  emails when the provisional list changes
- **bulk and block deals**, marked on the chart and tagged on shortlist rows
- **style factor exposures** after Bloomberg TLTS / MAC3: a Snapshot panel, a Factors
  screen, and the shortlist's factor tilt
- **news volume and sentiment** from GDELT, per name and for the shortlist
- **a live Markets board:** NIFTY, SENSEX, USD/INR, gold, S&P 500, Brent
- **a live Arbitrage screen:** cash & carry, reverse carry and calendar spreads over
  every NSE future

**It is not** a backtester, an order router, an intraday signal system, or a position
book.

## Who uses it

Three people on one desk, including the person who commissioned it. Not a public
product, not a SaaS, no multi-tenant concerns, no onboarding funnel.

*Assumption:* the "three people" figure comes from the README's "a dashboard three
people open once a day"; the login page's user list is the only hard evidence of
scale.

## The use scene — this is what the design has to serve

*Assumption, drawn from the daily GitHub Actions cron at 14:15 UTC and the EOD-only
data model:* the tool is opened **after the close**, on a desktop, probably beside
other terminals, to answer one question:

> **What fired today, is the market backdrop supportive, and what would the position
> look like?**

It is opened repeatedly — the same person, most weekdays, for months. That single
fact governs every design decision that follows:

* Motion that delights on the first view is friction on the twentieth.
* Density is a feature. These users read numeric tables fluently and do not need
  them softened into cards.
* Nothing decorative earns its pixels. Anything that is not data, structure, or a
  necessary caveat is noise the user pays for every single day.

## Mode

**Operate.** The visitor completes a task. Scanability, consistency and the real usage
scene outrank expression. Brand lives in precise details, not in presence.

## Product truths the design must not break

These are not style choices; they are commitments the app makes about its own honesty,
and the interface is where most of them are kept or broken.

1. **No edge is claimed.** The five timing cells, the S/R zones and the chart patterns
   are all explicitly unbacktested. The disclaimer is defined once in
   `app/config.py::DISCLAIMER`, returned in API meta, and rendered above the fold. It
   can be hidden for a page load and returns on reload, deliberately.
2. **Colour means state.** Red is a loss or a stop. Green is a gain or a trigger.
   Amber is caution. Nothing decorative takes colour.
3. **State is never colour alone.** A loss is red *and* signed *and* positioned.
4. **Empty is an answer.** "No resistance found" and "not computed" must never look
   alike; a missed scan and a day nothing qualified must never look alike.
5. **Entries are next-open references**, not fills. The bar that fired has closed.
6. **Staleness is stated**, never implied — a fortnightly panel cannot show its own age.

## Surfaces

| Route | Purpose |
|---|---|
| `/` | Dashboard: regime, intraday live scan, trending sectors, sectoral liquidity, shortlist (deal and ex-date tags), factor tilt, shortlist news, risk footer |
| `/history` | The last two weeks of shortlists, and what recurred |
| `/snapshot/:isin` | One name: chart (deals, levels, patterns, drag-to-measure), metrics, factor exposures, news |
| `/factors` | The universe ranked on one style factor |
| `/markets` | Live cross-market board, every tile labelled with its source |
| `/arbitrage` | Live carry and calendar spreads, executable vs last-price |
| `/guide` | The in-app manual |
| `/login` | Auth. Server-rendered, must work before any bundle loads |

## Constraints

* **Context never becomes signal.** Deals, factors, news, Markets and Arbitrage are
  shown beside the shortlist and never feed it. Each fails on its own, and says so.
* **Live is labelled live.** The intraday scan is provisional; the 16:30 scan on
  closed bars is the list of record, and the two are never shown as one.
* **Read-only on the pipeline**, enforced by Postgres, not convention.
* **Verified securities only**, enforced by a join rather than a filter.
* Served from a free Render instance; the entry bundle has a hard **100 KB gzipped
  budget** enforced by a test.
* Payloads are precomputed once per scan — the answers change exactly once a day.

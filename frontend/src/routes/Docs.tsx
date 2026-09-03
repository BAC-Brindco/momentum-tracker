import { useState } from 'react'

// The in-app manual. Reachable from the top right, so somebody handed this tool can
// learn it without being walked through it or reading the repo.
//
// Deliberately hand-written rather than rendered from README.md: the README is for
// whoever maintains the code (endpoints, traps, schema), and this is for whoever
// reads the screen. Mixing them produces a document that serves neither.

const SECTIONS = [
  { id: 'what', label: 'What it is' },
  { id: 'funnel', label: 'How a name gets listed' },
  { id: 'signals', label: 'The five cells' },
  { id: 'sizing', label: 'Entry, stop and size' },
  { id: 'regime', label: 'Regime and the book multiplier' },
  { id: 'flows', label: 'Sectoral liquidity' },
  { id: 'chart', label: 'Reading the chart' },
  { id: 'limits', label: 'What it does not do' },
  { id: 'daily', label: 'Daily routine' },
] as const

export default function Docs() {
  const [active, setActive] = useState<string>('what')

  return (
    <div className="docs">
      <nav className="docs__nav">
        <div className="docs__navtitle">Contents</div>
        {SECTIONS.map((s) => (
          <a
            key={s.id}
            href={`#${s.id}`}
            className={`docs__navlink${active === s.id ? ' docs__navlink--on' : ''}`}
            onClick={() => setActive(s.id)}
          >
            {s.label}
          </a>
        ))}
      </nav>

      <article className="docs__body">
        <h1>How the momentum tracker works</h1>
        <p className="docs__lede">
          A daily end-of-day scanner over NSE equities. It ranks the tradeable
          universe on relative strength, checks each strong name for a timing
          trigger, and sizes the ones that fire off a fixed rupee risk. Everything it
          shows is computed after the close from adjusted prices.
        </p>
        <p className="docs__lede">
          The dashboard reads <strong>top-down</strong>: the market call first, then
          where money is going, then the names. That order is the argument — the
          regime sets the size multiplier every position uses, and the sector flows
          are the independent check on the shortlist&apos;s sector column.
        </p>

        <h2 id="what">What it is</h2>
        <p>
          Every number on the dashboard comes from one nightly scan. The scan reads
          the <code>nse-eod</code> pipeline&apos;s corporate-action-adjusted price
          panel — it never scrapes prices itself, and it cannot write to that data.
        </p>
        <p>
          <strong>Adjusted prices throughout.</strong> A 1:10 split would otherwise
          look like a 90% crash and fire every breakdown signal at once. Because the
          series is adjusted, a split shows no jump — which is correct but hides that
          anything happened, so corporate actions are marked on the chart with
          circles.
        </p>
        <p>
          <strong>Verified securities only.</strong> The pipeline flags a security as{' '}
          <code>verified</code> only when its price history has no unresolved
          corporate-action problem. Candidate selection joins that list rather than
          filtering on it, so an unverified name cannot appear even by mistake.
          Asking for one directly returns 403.
        </p>

        <h2 id="funnel">How a name gets listed</h2>
        <p>Five stages, each of which throws names away:</p>
        <ol className="docs__steps">
          <li>
            <strong>Liquidity and safety gate.</strong> Verified, in the pipeline&apos;s
            tradeable universe, 20-day average traded value at or above the ADV floor,
            close above the price floor, and on an eligible series (EQ main board plus
            the SME platform).
          </li>
          <li>
            <strong>Enough history.</strong> At least 260 sessions — 252 for the
            52-week high, 220 for SMA200 and its slope. A recent listing is dropped
            rather than given a 52-week high computed from 40 days.
          </li>
          <li>
            <strong>Relative strength cut.</strong> RS is the 126-day return{' '}
            <em>skipping the last five days</em>, divided by 126-day realised
            volatility. The skip stops the scan buying a name that went vertical this
            week; the volatility divisor stops a wild 200% mover outranking a steady
            60% grinder. Only the top slice by percentile continues.
          </li>
          <li>
            <strong>A timing trigger must fire.</strong> Strong RS makes a name{' '}
            <em>eligible</em>. It becomes a <em>candidate</em> only when one of the
            four trigger cells fires on the latest bar.
          </li>
          <li>
            <strong>Rank.</strong> By conviction, then RS, then liquidity.
          </li>
        </ol>
        <p className="docs__aside">
          The counts under the shortlist heading show this funnel for the current
          scan, so you can always see how many names each stage removed.
        </p>

        <h2 id="signals">The five cells</h2>
        <p>
          Four are <strong>triggers</strong> — any one of them can put a name on the
          list. The fifth is <strong>context</strong>: it adds conviction and never
          qualifies a candidate on its own.
        </p>
        <table className="docs__table">
          <thead>
            <tr>
              <th>Cell</th>
              <th>Kind</th>
              <th>What has to be true</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>Breakout</strong></td>
              <td>trigger</td>
              <td>
                Highest close of the last 55 bars, clearing the <em>prior</em> 55-day
                high by at least 0.25 ATR, on at least 2× the 20-day median volume,
                and not a circuit-limit day. The ATR buffer separates a real break
                from a tick through a round number; the circuit rule excludes a close
                locked at the band, where nobody could transact size.
              </td>
            </tr>
            <tr>
              <td><strong>MA cross</strong></td>
              <td>trigger</td>
              <td>
                SMA20 crossed above SMA100 <em>on this bar</em>, with close above
                SMA200. The cross is the event — the state persists for months, and
                firing on the state would re-list the same name daily at ever worse
                prices.
              </td>
            </tr>
            <tr>
              <td><strong>Squeeze</strong></td>
              <td>trigger</td>
              <td>
                ATR has contracted to 70% or less of its value 20 bars ago, then price
                breaks the prior 20-day high on 1.5× median volume. It detects
                contraction followed by expansion. It does <em>not</em> measure
                successive pullback depths, so it will miss a multi-wave setup that
                finished tightening earlier and will catch a quiet drift that happens
                to break out.
              </td>
            </tr>
            <tr>
              <td>
                <strong>Pullback</strong> <span className="trigger__tag">dip</span>
              </td>
              <td>trigger</td>
              <td>
                The only cell that buys weakness. Close above a <em>rising</em> SMA200
                (above a falling one is the right shoulder of a top), a 5-day low
                within 2% of a rising SMA20 or SMA50, and RSI(2) crossing <em>up</em>{' '}
                through 10. The upturn is the trigger, not the low reading — RSI(2)
                can sit under 10 for days while price keeps falling.
              </td>
            </tr>
            <tr>
              <td><strong>TS mom</strong></td>
              <td>context</td>
              <td>
                90-day return (skipping the last week) is positive. Most strong-RS
                names pass it, which is the point: a name with high cross-sectional RS
                and negative absolute momentum is the interesting exception.
              </td>
            </tr>
          </tbody>
        </table>
        <p>
          A row showing <span className="sigcell__count">2×</span> fired two
          independent triggers on the same bar. Hover any trigger for its exact rule,
          and open the row to see every cell&apos;s state — including{' '}
          <em>why</em> the ones that did not fire did not.
        </p>

        <h2 id="sizing">Entry, stop and size</h2>
        <p>
          <strong>Entry is a next-open reference.</strong> This is an end-of-day scan:
          the bar that fired has already closed, so the earliest executable price is
          the next session&apos;s open. The entry shown is the signalling close, used
          as the reference for the stop and the size.
        </p>
        <pre className="docs__code">{`risk budget = BOOK_VALUE × RISK_PCT × regime multiplier
1R          = entry − stop
shares      = floor(risk budget / 1R)`}</pre>
        <p>
          Sizing off 1R rather than a fixed rupee amount means{' '}
          <strong>every position risks the same money</strong> regardless of the
          stock&apos;s volatility. A wide-ATR name gets fewer shares, a tight one
          more. So a tight stop legitimately produces a large position — that is the
          arithmetic working, and the per-position cap is what guards it.
        </p>
        <p>
          Stops are 2×ATR below entry for the trend cells. The pullback cell overrides
          this with a stop below the swing low, because a dip entry sits near support
          and a fixed 2-ATR stop would sit far below the structure that justified the
          trade — which would triple the position.
        </p>
        <p>
          <strong>Caps are flags, not enforcement.</strong> Per-position and sector
          caps are checked and flagged in the Status column. Portfolio heat cannot be
          enforced, because real heat is open risk across positions you hold and this
          app has no position book. The footer&apos;s{' '}
          <em>prospective heat</em> is the risk the shortlist <em>would</em> add if
          every candidate were taken at full size.
        </p>

        <h2 id="regime">Regime and the book multiplier</h2>
        <p>
          The regime strip sets a multiplier that scales every position:{' '}
          <strong>risk-on ×1.0, neutral ×0.5, risk-off ×0.0</strong>. In risk-off the
          candidates are still computed and listed — you want to see what is setting
          up — but every size reads zero.
        </p>
        <p>Two independent inputs:</p>
        <ul>
          <li>
            <strong>Trend</strong> — the Nifty 50 index against its own 200-day
            average, and whether that average is rising.
          </li>
          <li>
            <strong>Breadth</strong> — the percentage of the gated universe closing
            above its own SMA200. Measured on the gated set, so it describes your own
            opportunity set rather than the whole exchange.
          </li>
        </ul>
        <p>
          India VIX is read alongside them, but <strong>only its high tail matters</strong>.
          An extreme VIX can block risk-on or force risk-off. A low VIX deliberately
          cannot upgrade the regime — complacency precedes several of the worst
          drawdowns on record.
        </p>
        <p>
          <strong>The &quot;mixed inputs&quot; badge is worth understanding.</strong>{' '}
          Trend and breadth often disagree — a weak index with broad participation, or
          the reverse. When they do, the strip says so, because a neutral state from
          active disagreement is a different market from one where both inputs are
          simply middling, and they otherwise look identical. The combination rule
          itself is named on the strip (<code>policy: min</code>) and is configurable;
          which rule is right has not been settled by testing.
        </p>

        <h2 id="flows">Sectoral liquidity</h2>
        <p>
          The shortlist&apos;s sector column and sector rank are computed from{' '}
          <em>price</em>. This panel is the independent check on whether money
          actually moved that way: FPI net investment per sector, from NSDL&apos;s
          custodial data. A sector topping the momentum ranking while foreign
          investors sold it is a materially different proposition from one where price
          and flow agree.
        </p>
        <p>
          A dot beside a sector name means you have candidates in it. Bars are scaled
          to the largest absolute flow in the fortnight; negative is net selling.
        </p>
        <p>
          <strong>Click any sector</strong> for its 60-fortnight history — about two
          and a half years. Bars carry the sign, and the line is the same series again
          so a run of fortnights reads as a trend rather than forty independent bars.
          One fortnight is a data point; a two-year run is what is worth allocating
          on. The header stats separate the two questions that look alike: the{' '}
          <em>net over the window</em> and <em>how many fortnights were buying</em> —
          a sector can net positive while selling in most periods, and neither implies
          the other.
        </p>
        <p className="docs__aside">
          A broad sector aggregates several NSDL sectors — Consumer Discretionary
          covers six — so each bar is their combined net. The chart footer names them.
        </p>
        <p>
          <strong>Two limits, both shown on the panel.</strong> The FPI sector series
          is <em>fortnightly</em> — NSDL publishes it per half-month period, so the
          panel refreshes about twice a month and always names the period it covers.
          And <em>DII has no sector breakdown at all</em>: NSDL reports it by
          institution type and the exchanges publish an aggregate, so no sector
          attribution exists in the source. DII therefore appears as a single
          market-wide figure, labelled as such. It is not split across sectors — doing
          so would manufacture numbers that looked exactly as real as the FPI ones.
        </p>

        <h2 id="chart">Reading the chart</h2>
        <p>
          Click any row to open its chart in place. The chip rows above the chart add
          and remove indicators; which ones exist is decided by the backend, so the
          chart and the metrics panel can never disagree about a value.
        </p>
        <ul>
          <li>
            <strong>Price lines</strong> — entry, stop and the 52-week high, labelled
            on the axis. For a name that is not a candidate today the entry and stop
            shown are hypothetical, on a 2×ATR stop, so the risk geometry is still
            visible.
          </li>
          <li>
            <strong>Markers</strong> — arrows for the triggers that fired on the last
            bar; circles for corporate actions.
          </li>
          <li>
            <strong>RSI(14)</strong> — scale pinned 0–100 with 30/70 guides.
            Autoscaling would make a 45–55 drift look violent.
          </li>
          <li>
            <strong>ADX(14)</strong> — trend strength, not direction. Below about 25
            is conventionally &quot;no trend&quot;.
          </li>
          <li>
            <strong>MACD (12/26/9)</strong> — the fast-minus-slow EMA line, its signal
            line, and the histogram of the difference, with a zero line. The first 26
            bars are blank on purpose: before the slow span fills, a crossing is an
            artefact of warm-up rather than a signal.
          </li>
        </ul>
        <p className="docs__aside">
          &quot;Full page&quot; opens the same chart at its own URL, which is the
          shareable link.
        </p>

        <h2 id="limits">What it does not do</h2>
        <p>
          <strong>No backtest exists.</strong> None of the five cells has been
          validated — no walk-forward, no out-of-sample test. The tool reports what
          fired and what a 1R-sized position would look like. It makes no claim that
          acting on it is profitable, and the ranking is not evidence of edge.
        </p>
        <ul>
          <li>No order routing and no broker connection. Nothing here places a trade.</li>
          <li>No position book, so no live portfolio heat or open-risk tracking.</li>
          <li>
            No intraday data. Every signal is end-of-day, and the scan runs after the
            session closes.
          </li>
          <li>
            No earnings dates, so no post-earnings-drift term. The source data carries
            AGM and EGM — meeting dates, not results dates — and treating those as
            earnings would be fabrication.
          </li>
          <li>
            Sector data comes from an external classification file, not the exchange.
            Coverage is about 93% of the gated universe; unmapped names show{' '}
            <em>unmapped</em> and are excluded from sector ranking rather than bucketed
            into an invented &quot;Other&quot; sector.
          </li>
        </ul>

        <h2 id="daily">Daily routine</h2>
        <ol className="docs__steps">
          <li>
            The <code>nse-eod</code> pipeline ingests the day&apos;s bhavcopy and
            index file after the close (about 19:00 IST) and rebuilds the adjusted
            panel.
          </li>
          <li>
            <code>momentum recompute-scan</code> rebuilds the shortlist and regime for
            the new session. It is keyed by trade date, so re-running replaces that
            day rather than appending.
          </li>
          <li>
            <code>momentum load-flows</code> refreshes sectoral liquidity — only worth
            running when a new NSDL fortnight has published.
          </li>
          <li>
            If the dashboard shows a <em>stale</em> banner, the pipeline has a newer
            session than the scan and prices have moved since these candidates were
            computed.
          </li>
        </ol>
      </article>
    </div>
  )
}

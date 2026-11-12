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
  { id: 'trending', label: 'Trending sectors' },
  { id: 'flows', label: 'Sectoral liquidity' },
  { id: 'recent', label: 'The last two weeks' },
  { id: 'live', label: 'Intraday live scan and emails' },
  { id: 'chart', label: 'Reading the chart' },
  { id: 'measure', label: 'Measuring a move' },
  { id: 'shapes', label: 'Trendlines and patterns' },
  { id: 'volume', label: 'Reading the volume pane' },
  { id: 'deals', label: 'Bulk and block deals' },
  { id: 'levels', label: 'Support and resistance' },
  { id: 'factors', label: 'Factor exposures' },
  { id: 'news', label: 'News volume and sentiment' },
  { id: 'markets', label: 'Markets board' },
  { id: 'arbitrage', label: 'Arbitrage: carry and calendars' },
  { id: 'options', label: 'Options: IV, expected move and OI' },
  { id: 'sentiment', label: 'Sentiment' },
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
          trigger, and sizes the ones that fire off a fixed rupee risk. The shortlist is
          computed after the close from adjusted prices. Around it sit a live intraday
          re-scan, bulk and block deals, factor exposures, news, a markets board and an
          arbitrage screen.
        </p>
        <p className="docs__lede">
          The dashboard reads <strong>top-down</strong>, and now also
          fast-to-slow: the market call, then what sectors did <em>today</em>, then
          where money went over the <em>fortnight</em>, then the names selected on a
          126-day lookback. That order is the argument — the regime sets the size
          multiplier every position uses, and the two sector panels are independent
          checks on the shortlist&apos;s sector column, one from price and one from
          flow. They disagree often, and the disagreement is the information.
        </p>

        <h2 id="what">What it is</h2>
        <p>
          Every number on the shortlist comes from one scan after the close. Prices
          come from <strong>Kite</strong>: each evening <code>kite-sync</code> pulls the
          day&apos;s candles for the whole NSE universe into the tracker&apos;s own
          price tables, adjusted for splits and bonuses. The NSE pipeline&apos;s tables
          add detail on top (delivery %, NSE turnover and the corporate-action feed),
          but the scan never depends on them.
        </p>
        <p>
          Around that core sit pages that are <em>not</em> end-of-day: the intraday
          live scan, the Markets board and the Arbitrage screen read live Kite quotes,
          and the news panel refreshes hourly. Each one says when its data is from.
          None of them feeds the official shortlist.
        </p>
        <p>
          <strong>Review gate.</strong> A name that moves more than 40% in one session
          is held out of the scan until someone checks it. Almost always that is a
          demerger or a corporate action Kite has not adjusted for, and scanning it
          would read the price drop as a crash.
        </p>
        <p>
          <strong>Adjusted prices throughout.</strong> A 1:10 split would otherwise
          look like a 90% crash and fire every breakdown signal at once. Because the
          series is adjusted, a split shows no jump — which is correct but hides that
          anything happened, so corporate actions are marked on the chart with
          circles.
        </p>
        <p>
          <strong>Verified securities only.</strong> A security counts as{' '}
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

        <h2 id="trending">Trending sectors</h2>
        <p>
          What each sector actually <em>did</em>, over 1 day, 1 week and 1 month, with
          the advance/decline split beside it. This is the fast counterpart to the
          shortlist&apos;s sector rank — and the only sector number on the page that
          can tell you about today.
        </p>
        <p>
          <strong>Why it has to be a separate panel.</strong> The shortlist&apos;s
          sector rank is a 126-day median relative strength that deliberately{' '}
          <em>skips the last five sessions</em>, so a one-week spike cannot buy a name
          onto the list. That makes it a slow number on purpose, and it means it
          cannot report what a sector did this week. A sector leading on 126-day RS
          but red over 1W is rolling over, and neither number alone says so.
        </p>
        <p>
          <strong>The figure is the median member&apos;s percentage change,
          equal-weighted.</strong> Median rather than average for the same reason the
          sector ranking uses it: one 20% mover would carry an otherwise flat sector to
          the top of an average, and the panel would report leadership that a single
          name manufactured.
        </p>
        <p className="docs__aside">
          <strong>This is not a sector index and will not match one.</strong> There is
          no market-cap weighting, because this database has no share count and no free
          float to weight by. A published sector index — NSE&apos;s, a
          broker&apos;s — can differ from these numbers by a lot when a sector&apos;s
          largest name diverges from its typical member. The panel prints this above
          the table rather than hiding it in a tooltip.
        </p>
        <p>
          The <strong>Breadth</strong> column is the share of members advancing, which
          is the question the advance/decline counts are really asking: is the whole
          sector moving, or two names and a lot of noise? A sector can post a positive
          median on 40% breadth, and that is a narrower move than the headline looks.
        </p>
        <p>
          <strong>Click any sector</strong> for the three biggest movers each way,
          named, so the median can be checked against the names that produced it rather
          than taken on faith. Those are always <em>today&apos;s</em> movers whichever
          horizon is selected.
        </p>
        <p>
          <strong>1D / 1W / 1M</strong> are trading sessions — 1, 5 and 21 — not
          calendar days, so a holiday week compares against a session that actually
          traded. That control does not refetch: all three horizons arrive together
          and the table simply re-sorts.
        </p>
        <p>
          <strong>Broad / Sector / Industry / Basic</strong> is the granularity, and
          it is the full NSE classification rather than a choice of two. The number on
          each button is how many buckets that level has:
        </p>
        <ul className="docs__list">
          <li>
            <strong>Broad (12)</strong> — macro-economic sectors. The same labels the
            shortlist&apos;s sector column and the liquidity panel use, so the default
            view agrees with the rest of the page. <em>Industrials, Healthcare.</em>
          </li>
          <li>
            <strong>Sector (22)</strong> — <em>Metals &amp; Mining, Oil, Gas &amp;
            Consumable Fuels.</em>
          </li>
          <li>
            <strong>Industry (58)</strong> — <em>Realty, Gas, Cement &amp; Cement
            Products.</em>
          </li>
          <li>
            <strong>Basic (184)</strong> — the granularity a public
            trending-sectors board shows. <em>Cables - Electricals, Housing Finance
            Company, Stockbroking &amp; Allied, Leather And Leather Products.</em>
          </li>
        </ul>
        <p>
          Changing level does fetch — four levels at once would be a 116 KB payload to
          draw the twelve rows the page opens with — but each level is cached on the
          server and kept in the browser once seen, so you pay for it once.
        </p>
        <p className="docs__aside">
          <strong>The finer the level, the fewer names behind each number.</strong> At
          Basic Industry the typical bucket holds about eight tradeable names, and 124
          of 165 fall below the minimum at which a median means anything. Those are
          marked <strong>thin</strong> and the header offers to hide them — 165 rows
          becomes 41. They are dimmed rather than dropped, because hiding them by
          default would quietly shrink the universe the panel claims to cover. This is
          not a flaw in the data; it is what splitting fourteen hundred names a hundred
          and eighty-four ways actually looks like.
        </p>
        <p>
          The <strong>n</strong> column is how many members were measurable over the
          selected horizon, and it differs per horizon: a name listed three weeks ago
          has no 1M change and is <em>excluded</em> from that median rather than
          counted as flat.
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

        <p>
          <strong>The freshness banner.</strong> Because this panel is fortnightly, it
          cannot show its own staleness the way a daily number can — &ldquo;August
          01-15&rdquo; looks exactly as authoritative in mid-September as it did in
          mid-August. So the app works out which period NSDL should have published by
          now, allowing a few days of publication lag, and says so when what is loaded
          is older than that. If the banner is absent, the panel is current. It can be
          dismissed for the current page load and returns on reload.
        </p>

        <h2 id="recent">The last two weeks</h2>
        <p>
          The dashboard answers <em>what qualifies today</em>. This answers{' '}
          <em>what has it been saying, and what does it keep saying</em> — the question
          that only appears after a fortnight of using the tool, and which cannot be
          answered from today&apos;s screen.
        </p>
        <p>
          The <strong>Seen before</strong> strip on the dashboard is the one-line
          version: names on today&apos;s list that also appeared on earlier sessions,
          with how many times. A name in its fifth appearance is not a new idea however
          it renders in the shortlist — it is one that has been available for a week and
          has not been taken, which is worth knowing before sizing it rather than after.
          <strong> Last 2 weeks</strong> in the sidebar opens the full view.
        </p>
        <p>
          <strong>Times and Streak are different numbers and both are shown.</strong>{' '}
          Times counts every scanned session a name qualified on, gaps included. Streak
          counts only the unbroken run ending at its most recent appearance, and breaks
          on any gap — a name that dropped off for a week and came back is a fresh
          setup, not a continuation.
        </p>
        <p>
          Their disagreement is the useful part. <strong>Times 6 with a streak of
          1</strong> is a name that keeps re-qualifying and keeps failing to hold, which
          is a different proposition from times 6 with a streak of 6 — and on any single
          morning those two look identical. That case is tagged{' '}
          <strong>on/off</strong>.
        </p>
        <p>
          The <strong>session grid</strong> puts every session side by side, one column
          each, with the rank the name held. Reading across a row shows whether a name
          is climbing the list or decaying down it while technically still on it.
        </p>
        <p className="docs__aside">
          <strong>A blank cell and a greyed column are not the same thing.</strong> A
          blank cell in a normal column means the name did not qualify that session — a
          real negative. A greyed column means <em>no scan ran</em>, which is no
          information at all. Every count on the page is out of the sessions that
          actually ran, and the line above the tables states that denominator, because
          reading a missed run as an absence of signal is how a broken scheduler gets
          mistaken for a market that went quiet.
        </p>

        <h2 id="live">Intraday live scan and emails</h2>
        <p>
          The <em>Intraday</em> section of the dashboard re-runs the end-of-day scan
          during market hours, every 15 minutes from 09:30 to 15:30 IST. It takes last
          night&apos;s closed history, adds today&apos;s forming bar from Kite (open,
          high, low, last price as the close, volume so far), and runs the same gate,
          signals and sizing over it. The result answers one question:{' '}
          <strong>if the session closed at this price, what would tonight&apos;s scan
          say?</strong>
        </p>
        <p>
          It is <strong>provisional</strong>. It never writes the official tables, and
          the 16:30 scan on closed bars is still the list of record. The dashboard shows
          the two apart: the newest live run, and a timeline of which names entered and
          left the list at which run.
        </p>
        <ul>
          <li>
            <strong>Volume is volume so far</strong>, not projected to a full day. At
            11:00 a name has maybe a third of its day&apos;s volume, so volume-confirmed
            triggers fire later intraday than at the close. That errs on the cautious
            side.
          </li>
          <li>
            <strong>Held out:</strong> a name whose Kite previous close differs from the
            stored close by more than 8% (a corporate action going ex today), and a name
            that has not traded today. Mixing today&apos;s bars with yesterday&apos;s in
            one ranking would compare two different days.
          </li>
          <li>
            <strong>Refuses stale history.</strong> If the stored closes are missing
            sessions (for example after a failed sync), the run fails and emails
            instead of building a list over the gap. Live lists from 16 to 22 October
            2026 were built over such a gap and are unreliable.
          </li>
          <li>Gate, ADV and India VIX are last night&apos;s values.</li>
        </ul>
        <p>
          <strong>Emails.</strong> The operator gets a mail when the live shortlist
          changes, the 16:30 list with a digest of the day&apos;s live runs, a{' '}
          <em>BACKUP RAN</em> notice when a GitHub backup schedule had to stand in for
          the primary trigger, and <em>FAILED</em> / <em>RECOVERED</em>, sent once per
          outage rather than every run.
        </p>

        <h2 id="chart">Reading the chart</h2>
        <p>
          Click any row to open its chart in place. The control bar above the chart is
          four labelled rows: <strong>Chart</strong> (how price is drawn — candles,
          line, area or OHLC bars) and <strong>Panes</strong>, then{' '}
          <strong>Overlays</strong>, then <strong>Shapes</strong>. Which indicators
          exist is decided by the backend, so the chart and the metrics panel can never
          disagree about a value.
        </p>
        <p>
          <strong>Candles are the default</strong> because a breakout is read from where
          the close sits against the open and which wicks were rejected. Switch to{' '}
          <strong>Line</strong> when the question is the shape of the trend rather than
          any individual session — four numbers per bar over two years is a lot of ink
          around an answer one line gives immediately.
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
        <ul>
          <li>
            <strong>SMA 5 and SMA 10</strong> — fast overlays, off by default; click
            their chips in the Overlays row.
          </li>
          <li>
            <strong>History back to 2019.</strong> The price scale fits the candles, so
            a long trendline or pattern line no longer squeezes them into a strip.
          </li>
          <li>
            <strong>Today&apos;s bar</strong> is the live Kite quote during market
            hours, at its last traded price.
          </li>
        </ul>
        <p className="docs__aside">
          &quot;Full page&quot; opens the same chart at its own URL, which is the
          shareable link.
        </p>

        <h2 id="measure">Measuring a move</h2>
        <p>
          <strong>Press on any session and drag to another.</strong> The chart shades the
          span, draws a line between the two closes, and shows the close-to-close return
          in % and ₹, both dates and closes, sessions and calendar days between them, the
          highest high and lowest low inside the span, and the worst peak-to-trough fall
          in closes (max drawdown). It always reads earlier → later, whichever way you
          drag.
        </p>
        <p>
          The measurement stays pinned when you let go and follows the chart as you zoom
          or pan. Click anywhere or press <strong>Esc</strong> to clear it. Because a
          plain drag now measures, <strong>panning is Shift+drag</strong>; wheel zoom and
          axis drags work as before. On a touch screen a drag still pans.
        </p>
        <p className="docs__aside">
          The figure is a price return, not a total return: splits and bonuses are
          adjusted, dividends are not.
        </p>

        <h2 id="shapes">Trendlines and patterns</h2>
        <p>
          Two chips in the <strong>Shapes</strong> row draw geometry over the price:{' '}
          <strong>Trendlines</strong> and <strong>Patterns</strong>. The number on each
          chip is how many were found. Both are off by default, because they are a
          second reading of the chart rather than part of it.
        </p>
        <p>
          <strong>A trendline here is not any two points joined up.</strong> The app
          draws a line through every pair of swing highs (or lows) far enough apart,
          then throws away every line price has since closed through. A line the market
          has already cut through is not a line anyone is trading against, and that one
          rule is what reduces hundreds of candidates to two or three. Lines are ranked
          by how many pivots sit on them — a third touch is the whole reason a
          trendline is interesting — and a broken one is drawn dotted rather than
          removed.
        </p>
        <p>
          <strong>Patterns</strong> covers double top and bottom, head &amp; shoulders
          and its inverse, rectangles, the three triangles, flags and pennants. Each one
          found is listed in a card beneath the chart with the facts a drawing cannot
          carry: which way it broke, how long ago, and on what volume.
        </p>
        <p>
          <strong>The four states are the useful part.</strong>
        </p>
        <ul className="docs__list">
          <li>
            <strong>confirmed</strong> — broke the way the shape implies.
          </li>
          <li>
            <strong>invalidated</strong> — broke the <em>other</em> way. The shape was
            wrong. A double top is a claim that price breaks down through the neckline;
            one that runs up through its own highs has been refuted, not fulfilled.
          </li>
          <li>
            <strong>failed</strong> — broke correctly, then closed straight back inside.
            This is the fakeout, and it is the main risk in trading breakouts.
          </li>
          <li>
            <strong>forming</strong> — not resolved yet.
          </li>
        </ul>
        <p>
          <strong>Volume decides whether a break is worth anything.</strong> A break on
          1.5× the 20-day median or more is marked volume-confirmed; below that it is
          labelled low volume and shown anyway, in amber. Hiding low-volume breaks would
          remove exactly the warning worth having.
        </p>
        <p className="docs__aside">
          <strong>None of this is backtested, and pattern-spotting is the part of
          technical analysis most prone to seeing faces in clouds.</strong> Loosen the
          tolerances and every chart contains every pattern; tighten them and none does.
          The thresholds are all named settings, each shape states the exact geometry it
          requires, and anything that resolved more than 40 sessions ago is dropped
          rather than left on screen looking current. The <em>measured target</em> is
          the textbook projection of the pattern&apos;s height — shown because it is the
          convention and because you can check it, not because price is expected to
          reach it.
        </p>

        <h2 id="volume">Reading the volume pane</h2>
        <p>
          The bars are green on an up day and red on a down day, and the{' '}
          <strong>dashed grey line is the 20-day median</strong>. That line is the
          point of the pane: a bar above it is a busier-than-usual session, which is a
          judgement you can make at a glance, where &ldquo;1.4L shares&rdquo; requires
          remembering what normal looks like for this particular name.
        </p>
        <p>
          <strong>Nothing is clipped; the scale is compressed instead.</strong> Across
          the names on this list the biggest day runs 40 to 115 times the typical one.
          On a plain linear scale that one bar flattens every other session to a
          sliver. The pane therefore defaults to a <strong>√ (square-root)</strong>{' '}
          scale: a 100× spike stands 10× as tall, spikes keep their order and their
          differences, and ordinary days stay visible. The <strong>Log</strong> chip
          compresses harder (equal ratios, equal heights); <strong>Linear</strong> is the
          raw picture.
        </p>
        <p>
          <strong>Amber bars are spikes</strong>: at least 4× the 20-day median. The
          note under the chart says how many there are.
        </p>
        <p>
          <strong>Hover any bar</strong> for the exact numbers: shares traded, the
          multiple of the 20-day median, delivery % and turnover (NSE&apos;s figure where
          the pipeline has it, otherwise an estimate), and any bulk or block deal that
          day. The line under the chart also gives the 20-session average delivery %.
        </p>

        <h2 id="deals">Bulk and block deals</h2>
        <p>
          A volume spike says a day was busy. A deal says <strong>who</strong> made it
          busy and which way. The chart marks every NSE bulk and block deal directly
          above the volume bar it explains:{' '}
          <strong>green ▼ a buy, red a sell, blue both sides</strong> on the same day.
          Only the first day of a run of deals is labelled, so a cluster does not stack
          text.
        </p>
        <table className="docs__table">
          <thead>
            <tr>
              <th>Kind</th>
              <th>What NSE reports</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Bulk</td>
              <td>One client trading more than 0.5% of the company&apos;s listed shares in a session</td>
            </tr>
            <tr>
              <td>Block</td>
              <td>A negotiated trade of at least 5 lakh shares or ₹10 cr, in the block-deal window</td>
            </tr>
          </tbody>
        </table>
        <p>
          <strong>On the shortlist</strong>, a name with a deal in the last 10 days
          carries a tag such as <code>BULK ▲ 11-04</code> (▲ buys, ▼ sells, ◆ both).
          Hover it for every deal&apos;s client, quantity and price. An upcoming
          corporate action from NSE&apos;s feed gets its own tag with the ex-date. Both
          are joined when the page loads, not frozen into the nightly scan, because the
          deals file is re-checked at 09:30 and 10:30.
        </p>
        <p>
          A deal in the last ten sessions also puts a <strong>banner</strong> above the
          chart naming the client, side, quantity and price, since recent deals are the
          ones that change how you read the setup. Every deal in the window is listed
          in a table under the chart, newest first. Hovering the day shows shares bought
          and sold and their value in ₹ crore.
        </p>
        <p className="docs__aside">
          The deals come from the daily deals report&apos;s database, read-only. They are
          context and never an input to the scan. If that source is unreachable the
          chart simply draws without marks. A deal newer than the last stored bar
          cannot be placed on the pane.
        </p>

        <h2 id="levels">Support and resistance</h2>
        <p>
          The dotted teal and mauve lines are support and resistance zones, with the
          table beneath the chart showing what each one is made of.
        </p>
        <p>
          <strong>Each zone switches on and off individually — click its row in the
          table.</strong> The coloured square in the <em>on</em> column is the colour
          of the line it controls, so the table doubles as the chart&apos;s legend. A
          switched-off zone stays listed but dims: its evidence is still worth reading,
          and &ldquo;not shown&rdquo; should never look like &ldquo;not found&rdquo;.
          <strong>hide all</strong> clears them in one go, and the{' '}
          <strong>S/R zones</strong> chip above the chart turns the whole set off.
        </p>
        <p>
          They are found, not drawn: the app locates <em>swing highs and lows</em> —
          bars that are the highest or lowest of the five sessions on either side —
          groups ones that sit at a similar price into a zone, and ranks the zones by
          how many times price turned there, discounted for how long ago.
        </p>
        <p className="docs__aside">
          <strong>This is one reproducible definition of a subjective idea, not the
          definitive levels.</strong> Two experienced traders mark different lines on
          the same chart and neither is wrong. What this guarantees is only that the
          same data always produces the same zones, and that every zone can be traced
          to the dated bars behind it — hover the last-touch date to see them. Like the
          five cells, it is <strong>unbacktested</strong>: the touch count describes
          what happened, and predicts nothing.
        </p>
        <p>
          <strong>Nothing is ever marked at this week's high, and that is on
          purpose.</strong> A swing high is only knowable once five more bars have
          closed below it. Marking today's high as a level would look impressive until
          tomorrow, when price runs through it and the line quietly moves — the
          repainting indicator problem. Every zone here was formed by bars that had
          already closed, which is the same rule as entries being next-open references.
        </p>
        <p>
          <strong>Zones rather than lines</strong>, because price turns in a region and
          a line at 1,247.30 claims a precision nobody has. The width of the band
          scales with the stock&apos;s ATR: two turns 2% apart are the same level in a
          name that swings 5% a day and two different levels in one that moves 1%.
        </p>
        <p>
          The <strong>Away</strong> column is the distance in ATRs, which is the number
          that says whether a level is in play. 6% away means something quite different
          for a quiet name than for a volatile one. Zones more than 8 ATR away are not
          shown at all — true facts about last year that cannot be reached in any
          horizon this tool addresses, and they crowd out the ones that can.
        </p>
        <p>
          <strong>flipped</strong> marks a zone built from swing <em>highs</em> that now
          sits <em>below</em> the price — resistance the stock has since cleared. That
          price is now above those turning points is a fact. Whether the level then acts
          as support is a claim this tool does not make.
        </p>
        <p>
          Most names on this shortlist show <strong>support only</strong>. That is not
          a gap: a name at its 52-week high has, by definition, nothing overhead. The
          panel says so in words so that &ldquo;none found&rdquo; is never mistaken for
          &ldquo;not computed&rdquo;.
        </p>

        <h2 id="factors">Factor exposures</h2>
        <p>
          The factor panel on each Snapshot, the <em>Factors</em> screen and the
          dashboard&apos;s <em>shortlist factor tilt</em> all read one nightly table of
          style exposures, modelled on Bloomberg&apos;s TLTS view of the MAC3 equity
          model. They describe <strong>what kind of stock</strong> a name is: big or
          small, cheap or expensive, high or low beta. They are not signals.
        </p>
        <p>
          <strong>Reading a number.</strong> Every exposure is a z-score (σ) against
          the scan&apos;s gated universe on that date:
        </p>
        <p>
          <code>z = (x − cap-weighted mean) ÷ equal-weighted standard deviation</code>
        </p>
        <p>
          The cap-weighted mean puts the market itself at 0 on every factor, so{' '}
          <strong>0 means &ldquo;like the index&rdquo;</strong>, not &ldquo;like the
          median stock&rdquo;. The equal-weighted spread stops a few mega caps from
          setting the scale for 2,800 names. Because the index is mega-cap heavy, the
          typical small cap reads strongly negative on Size, and a shortlist of small
          caps shows up as a large negative Size tilt. That tilt is real, not a bug.
        </p>
        <p>
          Raw inputs are clipped at the median ± 5 robust deviations (MAD) before
          scaling. A percentile clip would give the 16 largest companies an identical
          Size exposure; this clip only catches genuine outliers. Exposures are then
          capped at ±3σ and re-centred.
        </p>
        <table className="docs__table">
          <thead>
            <tr>
              <th>Factor</th>
              <th>Read high as</th>
              <th>Built from</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Beta</td>
              <td>moves more than the market</td>
              <td>
                One year of daily returns on NIFTY 500, quarter half-life weights, plus a
                one-day-lagged market term (Dimson). Illiquid Indian small caps react to
                the market a day late, and a plain beta reads them near zero.
              </td>
            </tr>
            <tr>
              <td>Residual vol</td>
              <td>noisy for its own reasons</td>
              <td>Volatility of that regression&apos;s residuals</td>
            </tr>
            <tr>
              <td>Volatility</td>
              <td>a risky stock overall</td>
              <td>Beta and residual vol together</td>
            </tr>
            <tr>
              <td>Momentum</td>
              <td>a past-year winner</td>
              <td>12-month return skipping the last month</td>
            </tr>
            <tr>
              <td>Long-term reversal</td>
              <td>a long-run winner</td>
              <td>5-year return minus the latest year; blank for names listed under 5 years</td>
            </tr>
            <tr>
              <td>Liquidity</td>
              <td>easy to trade</td>
              <td>Share turnover and Amihud price impact (no bid-ask in daily data)</td>
            </tr>
            <tr>
              <td>Size</td>
              <td>large cap</td>
              <td>Log market cap</td>
            </tr>
            <tr>
              <td>Midcap</td>
              <td>sits in the mid-cap band</td>
              <td>
                A hump centred on market-cap ranks 101–250, SEBI&apos;s mid-cap band.
                Still correlated with Size; read the two together.
              </td>
            </tr>
            <tr>
              <td>Value</td>
              <td>cheap</td>
              <td>Valuation and Earnings Yield together (the Style Summary&apos;s Value)</td>
            </tr>
            <tr>
              <td>Valuation</td>
              <td>cheap on book, sales and cash flow</td>
              <td>B/P, S/P, FCF/P</td>
            </tr>
            <tr>
              <td>Earnings yield</td>
              <td>cheap on earnings</td>
              <td>E/P, EBIT/EV (trailing; no forward estimates)</td>
            </tr>
            <tr>
              <td>Variability</td>
              <td>uneven business</td>
              <td>
                A proxy: how much 3-, 5- and 10-year sales and profit growth disagree,
                and how far ROE sits from its 5-year mean. The feed has no year-by-year
                history, so this tracks MAC3&apos;s direction, not its numbers.
              </td>
            </tr>
            <tr>
              <td>Dividend yield</td>
              <td>high payer</td>
              <td>Trailing yield</td>
            </tr>
            <tr>
              <td>Growth</td>
              <td>fast grower</td>
              <td>5-year sales and profit CAGR</td>
            </tr>
            <tr>
              <td>Profitability</td>
              <td>high returns on capital</td>
              <td>ROE, ROA, net margin</td>
            </tr>
            <tr>
              <td>Leverage</td>
              <td>heavily indebted</td>
              <td>Debt/book, debt/market cap. Blank for lenders, whose deposits count as debt.</td>
            </tr>
            <tr>
              <td>Quality</td>
              <td>sound and profitable</td>
              <td>Profitability, minus leverage, plus Piotroski F-score</td>
            </tr>
            <tr>
              <td>Idiosyncratic return (1D–180D)</td>
              <td>outran its market and peers</td>
              <td>
                Return minus beta × market minus the peer group&apos;s move, summed over
                the window and scaled so 0 is &ldquo;no stock-specific move&rdquo;
              </td>
            </tr>
          </tbody>
        </table>
        <p>
          <strong>Peers.</strong> The Snapshot compares a stock with its industry when
          at least eight universe names share it, and with its broad sector otherwise.
          Peer averages are cap-weighted, like TLTS.
        </p>
        <p>
          <strong>Three views on the Snapshot panel.</strong>{' '}
          <em>Style Summary</em> and <em>PORT MAC3</em> list the factors in
          Bloomberg&apos;s own order, so the page can be held against a TLTS screen line
          by line. <em>All factors</em> is the full grouped set, including the
          composites and idiosyncratic windows Bloomberg does not show. The page
          remembers your choice. In the two Bloomberg views a short summary sits above
          the table: which factors are at least 0.5σ above or below the market, and
          which are unusual against the stock&apos;s own last three months.
        </p>
        <p>
          <strong>Reading a row.</strong> The bar is the stock on a fixed ±3σ axis; the
          tick is its peers&apos; average. The thin band under the bar is the{' '}
          <strong>three-month range</strong> with the median notched (TLTS&apos;s
          Exposure History box). The columns give the peer value, the stock&apos;s
          percentile among peers, and a 6-month trend line. Hover a row for the
          definition and the raw input (β, P/B, ROE…).
        </p>
        <p>
          <strong>The Factors screen</strong> (<code>/factors</code>) ranks the whole
          universe on one factor, with a distribution chart (today&apos;s shortlist
          ticked under the axis), the top and bottom 15, and a sortable, filterable
          table. A factor with a single input (Momentum, Size, Long-term reversal) ranks
          on the raw value, because the ±3σ cap ties the tails; a composite has no
          single raw number and ranks on σ.
        </p>
        <p>
          <strong>Shortlist factor tilt</strong> (dashboard, under the shortlist) is the
          list&apos;s average exposure on each factor against the market at 0, with its
          recent trend. It shows what the list holds besides momentum: on 22 October
          2026 the ten names averaged −2.5σ Size, a small-cap list. Click a factor to
          rank the universe by it.
        </p>
        <p>
          <strong>History.</strong> The price factors were backfilled a year, so their
          trend lines are full. The statement factors start on 23 October 2026, because
          the Screener data is a current snapshot.
        </p>
        <p className="docs__aside">
          Where these are not MAC3&apos;s numbers: fundamentals come from a Screener
          snapshot and are <strong>not point-in-time</strong>, so exposure history only
          moves for the price factors and the statement factors are blank before the
          latest date. There is no consensus feed, so no forward earnings yield or
          forward growth, and no bid-ask spread in Liquidity. Each departure is a data
          limit, and the panel labels it.
        </p>

        <h2 id="news">News volume and sentiment</h2>
        <p>
          The <em>News</em> panel on every Snapshot follows Bloomberg&apos;s News
          Publication Count and Positive / Negative Sentiment Count. The top pane counts
          articles naming the company in each 30-minute slot over the last 7 days, under
          the close; the <em>30D · daily</em> view does the same per day. The lower pane
          puts positive stories above the line and negative below. Underneath is the
          headline list, newest first, one row per distinct title, marked + / − / · and
          linked to the article.
        </p>
        <ul>
          <li>
            <strong>Heat</strong> — today&apos;s article count against the name&apos;s own
            30-day daily normal. 3.0 means three times its usual coverage.
          </li>
          <li>
            <strong>Sentiment</strong> — the average story label over 7 days, from −1
            (all negative) to +1 (all positive).
          </li>
        </ul>
        <p>
          <strong>Shortlist news</strong> on the dashboard gives each shortlisted
          name&apos;s articles in the last 24 hours, heat, the positive / negative split,
          7-day sentiment and its latest headline, sorted by heat.
        </p>
        <p className="docs__aside">
          The source is GDELT&apos;s Global Knowledge Graph: English plus machine-translated
          Hindi and regional press, refreshed hourly. Companies are matched by exact
          name, not &ldquo;contains&rdquo;, so the Infosys Prize is not Infosys news. Where
          it differs from Bloomberg: <strong>tone is the article&apos;s, not the
          company&apos;s</strong>, so a negative story naming a company in passing counts
          against it; times are when GDELT processed the story, usually within half an
          hour; and <strong>small caps are thin</strong>. Most shortlisted small caps get
          no coverage on most days, and the panel says so instead of drawing an empty
          chart.
        </p>

        <h2 id="markets">Markets board</h2>
        <p>
          The <em>Markets</em> page is a live cross-market board: NIFTY 50, SENSEX,
          USD/INR, gold, the S&amp;P 500 and Brent, each with an intraday chart. Every
          tile prints what it is and where it came from.
        </p>
        <table className="docs__table">
          <thead>
            <tr>
              <th>Tile</th>
              <th>Source</th>
              <th>Read it as</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>NIFTY 50, SENSEX</td>
              <td>Kite</td>
              <td>The indices themselves</td>
            </tr>
            <tr>
              <td>USD/INR</td>
              <td>Kite, NSE currency future</td>
              <td>The near-month future. Kite has no spot rate, so it sits a few paise of forward premium above spot.</td>
            </tr>
            <tr>
              <td>Gold</td>
              <td>Kite, MCX GOLD future</td>
              <td>
                ₹ per 10 g, plus $/oz converted at live USD/INR. MCX includes India&apos;s
                import duty, so it reads 6–9% above COMEX.
              </td>
            </tr>
            <tr>
              <td>S&amp;P 500</td>
              <td>CNBC, Yahoo as fallback</td>
              <td>The real index, in USD, with the CME E-mini future as a live second line</td>
            </tr>
            <tr>
              <td>Brent</td>
              <td>CNBC, Yahoo as fallback</td>
              <td>ICE Brent in USD. MCX crude is WTI, about $11 below Brent, so it is not used.</td>
            </tr>
          </tbody>
        </table>
        <p className="docs__aside">
          Futures roll by calendar, not volume, so a tile never jumps contracts
          mid-morning. The two outside feeds are cross-checked: a disagreement over 0.75%
          is flagged, and if both fail the last good price is shown for up to 30
          minutes, marked <em>stale</em>. The board is display only; nothing the scan
          computes reads it.
        </p>

        <h2 id="arbitrage">Arbitrage: carry and calendars</h2>
        <p>
          The <em>Arbitrage</em> page is the one live screen. Unlike everything else
          in this guide it is not end-of-day: it reads Kite quotes for every NSE
          future (near, next and far month) and its underlying, refreshes every five
          seconds while the market is open, and keeps no history. It needs that
          morning&apos;s Kite login; without it the page says so.
        </p>
        <table className="docs__table">
          <thead>
            <tr>
              <th>Trade</th>
              <th>Legs</th>
              <th>When it pays</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Cash &amp; carry</td>
              <td>long stock, short future</td>
              <td>Held to expiry, the future&apos;s premium, net of cost, beats your hurdle rate</td>
            </tr>
            <tr>
              <td>Reverse carry</td>
              <td>short stock, long future</td>
              <td>You sell stock you already hold and park the cash; pays when the future&apos;s discount, plus the hurdle the cash earns, exceeds cost</td>
            </tr>
            <tr>
              <td>Calendar</td>
              <td>short far, long near (or reverse)</td>
              <td>The far month is rich (sell the calendar) or cheap (buy it) against the near</td>
            </tr>
          </tbody>
        </table>
        <p>
          <strong>Basis and annualising.</strong> The carry is the premium F/S − 1. The
          future converges to spot at expiry, so holding both legs locks it in. To
          compare tenors it is annualised as basis × 365 ÷ days to expiry. A calendar
          spread F<sub>far</sub>/F<sub>near</sub> − 1 over the days between the expiries
          is the market&apos;s <em>implied forward carry</em>; the gap between that and
          the near-month carry is the <strong>kink</strong> in the term structure.
        </p>
        <p>
          <code>edge = (executable basis − round-trip cost) × 365 ÷ days − hurdle</code>
        </p>
        <p>
          <strong>Executable vs last price.</strong> Every row is priced twice. The{' '}
          <em>executable</em> figure crosses both spreads: carry sells the future at
          its bid and buys the stock at its ask. It exists only when both books have
          quotes. After hours, or on a contract nobody is quoting, the row falls back
          to last-traded prices and is marked non-executable. While the market is
          open, executable rows sort first.
        </p>
        <p className="docs__aside">
          Treat last-price rows with suspicion. A thin future&apos;s last trade can be
          hours older than the stock&apos;s, and annualising turns a 0.2% mismatch on a
          23-day future into about 3%. On a closed-market day the extremes (±30%) are
          almost all this.
        </p>
        <p>
          <strong>Costs and hurdle.</strong> The defaults are statutory costs per round
          trip, without brokerage: about <strong>27 bp</strong> for cash &amp; carry
          (delivery STT 0.10% on each side, futures STT 0.05% since April 2026, stamp,
          exchange and SEBI fees) and about <strong>10.7 bp</strong> for a calendar
          (futures only). Hover either cost input for its breakdown. At 27 bp a 30-day
          carry needs about 3.3% annualised just to break even. The hurdle (default
          6.5%) is your cost of money; set it to what your cash actually earns. Cost,
          hurdle, segment, minimum open interest and the executable-only switch
          re-rank the tables without fetching new quotes.
        </p>
        <p>
          <strong>Reading the page.</strong> The KPI row counts carries above the
          hurdle, reverse opportunities, and rich and cheap calendars, and shows the{' '}
          <em>median stock carry</em>, the going rate across the market. The index
          table shows each index&apos;s term structure. The map plots every stock&apos;s
          near carry against its forward carry: names on the diagonal have a flat curve,
          names above it have a rich far leg, and the horizontal line is the hurdle. Names that clear it after costs are labelled.{' '}
          <em>RV z</em> on the carry table is a name&apos;s near carry against that
          median in robust standard deviations: a high z is rich relative to the
          market even when its absolute edge is below the hurdle.
        </p>
        <p className="docs__aside">
          What the screen leaves out: <strong>dividends</strong> (an ex-date before
          expiry makes the basis look thin, but a carry holder receives the dividend,
          so carry is understated and a reverse-carry seller owes it), the{' '}
          <strong>F&amp;O ban list</strong>, margin, and brokerage. Stock futures
          settle physically, so a carry held to expiry delivers. Research on this
          market (Strategy_13) found the average futures basis tracks the call rate
          and end-of-day dislocations revert within a day. The edge, when there is
          one, is in live executable spreads, not in yesterday&apos;s closing basis.
        </p>

        <h2 id="options">Options: IV, expected move and OI</h2>
        <p>
          Every NSE F&amp;O underlying has an option chain, and the chain prices
          things the price history cannot: how much the market expects the name to
          move, whether an event is priced before expiry, and how futures positions
          are being built. The <em>Options</em> panel on each Snapshot reads that
          chain live from Kite; the <em>Options</em> page ranks every name on the
          stored sweep (<code>momentum options</code>, once a session after the Kite
          sync and again during the day). Nothing here enters the scan: it is context
          for a trade the scan has already proposed.
        </p>
        <table className="docs__table">
          <thead>
            <tr>
              <th>Figure</th>
              <th>How it is computed</th>
              <th>How to read it</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>ATM IV and its percentile</td>
              <td>Black-76 on the forward, bisection, interpolated at the forward across the two nearest strikes; percentile against the name&apos;s own stored history once 20 sessions exist</td>
              <td>A high percentile means the market is already charging for a big move; a cheap IV on a strong name is the better entry</td>
            </tr>
            <tr>
              <td>Expected move</td>
              <td>F × σ × √T to the near expiry; the one-day σ is σ ÷ √252. The ATM straddle premium is shown beside it as the market&apos;s own price for the same thing</td>
              <td><strong>Stop vs option sigma</strong> is the trade&apos;s stop distance in one-day sigmas. Under 1.0 the stop sits inside one ordinary day&apos;s priced move and will be hit by variance, not by thesis failure</td>
            </tr>
            <tr>
              <td>25δ skew</td>
              <td>IV of the 25-delta put minus the 25-delta call, interpolated on each wing&apos;s own delta</td>
              <td>Steep put skew on a momentum leader is hedging demand, usually late in the move; calls bid over puts is speculative chasing</td>
            </tr>
            <tr>
              <td>PCR, max pain, walls</td>
              <td>Put OI over call OI; the expiry price that minimises option holders&apos; total payout; the strikes carrying the most call and put OI</td>
              <td>The walls are levels the market has paid to defend, drawn dashed on the price chart. Near expiry, price tends to pin toward max pain</td>
            </tr>
            <tr>
              <td>Futures OI build-up</td>
              <td>Sign of the near future&apos;s price change against the sign of total futures OI change versus the last stored session, with 0.25% and 1% tolerances</td>
              <td><strong>Long build-up</strong> (price up, OI up) is new longs paying up; <strong>short covering</strong> (price up, OI down) is shorts leaving, which tends to fade. A breakout on the first persists better than one on the second</td>
            </tr>
            <tr>
              <td>Event priced</td>
              <td>Near and next total variance split into a flat base rate plus one jump: E = V₁ − b·T₁ with b = (V₂ − V₁)/(T₂ − T₁). Flagged when √E is at least 2% (0.6% for an index), explains a third of the near expiry&apos;s variance, and the near expiry is not within two days</td>
              <td>There is no results calendar in this database; this is the market&apos;s own. A flagged name has a results print or similar inside the near expiry, and a stop sized on ATR will not survive it</td>
            </tr>
          </tbody>
        </table>
        <p>
          <strong>Units and honesty.</strong> Open interest is shown in contracts (the
          API carries units, as Kite and NSE do). OI change exists only against the
          last stored session, so it is blank until the sweep has run on two days. IV
          is solved only from a live book or a strike that traded today: a stale last
          print on a dead strike gets no IV and is greyed, because solving it once
          produced a 125% vol on an untraded December put and a fictional 26% event.
          An expiry whose call and put IV disagree at the money by more than six vol
          points is marked <em>thin</em> and kept out of the term structure. NSE lists
          weekly index options but only monthly index futures, so index expiries with
          no future use the put-call-parity forward.
        </p>
        <p>
          <strong>On the chart.</strong> The same sweep is drawn through time on the
          Snapshot chart, the way deals are: <em>OI walls &amp; max pain</em> are stepped
          dashed lines that jump when the defended strike moves; the{' '}
          <em>expected-move cone</em> is the ±1σ band the chain prices from the last bar
          to expiry (√t-shaped, so a stop or the 52-week high can be read against it);
          dots under the bars are each session&apos;s futures OI build-up (green long
          build-up, red short build-up, amber short covering, grey long unwinding); an
          amber square marks the first session an event was priced. Two panes can be
          switched on: <em>Implied vs realised vol</em> (ATM IV against 20-session
          realised, both annualised) and <em>Futures OI change</em> (the session&apos;s
          change in total futures OI, coloured by its build-up). Hovering a bar adds the
          chain&apos;s numbers for that session to the tooltip.
        </p>
        <p>
          <strong>Positioning by strike.</strong> Under the chart, after Vtrender&apos;s
          Spectrum: put and call open interest per strike facing each other across the
          strike column, the session&apos;s change as an inner bar, net OI, and a{' '}
          <em>gamma density</em> column. The density is this project&apos;s construction,
          open interest × Black-76 gamma × F²/100, the rupee delta hedgers must trade per 1%
          move at each strike; its peak is where the pull concentrates and its lean says
          which side of spot the pull sits. Vtrender publishes no formula for its own.
          A wall is where writers are defending, not automatic support or resistance, and a
          wall that is unwinding is a weakening defence.
        </p>
        <p className="docs__aside">
          The hedge card prices a NIFTY put under the official shortlist: each
          candidate&apos;s sized notional times its factor-job beta (1.0 where there is
          none), divided by the index contract value, rounded to lots, priced off the
          stored monthly chain. It is the cost of the insurance, not a recommendation to
          buy it. Dealer gamma is not attempted: NSE publishes no dealer positioning,
          and inferring it from open interest alone would be a guess dressed as a number.
        </p>

        <h2 id="sentiment">Sentiment</h2>
        <p>
          The <em>Sentiment</em> panel under the Options read puts the inputs that
          describe how crowded the mood is in one place. It is <strong>not a score</strong>:
          every input is shown with its own number and the band it falls in, and the
          one-line read at the top only counts which way the bands lean. The bands are
          round numbers from desk practice, not fitted, and nothing here changes a
          position size; the regime strip does that.
        </p>
        <table className="docs__table">
          <thead>
            <tr>
              <th>Input</th>
              <th>Source</th>
              <th>Bands</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>NIFTY put/call OI</td>
              <td>the stored option sweep, near expiry</td>
              <td>above 1.2 put-heavy (the index book is hedged: <em>fear</em>); below 0.7 call-heavy (calls chased, little protection: <em>confidence</em>)</td>
            </tr>
            <tr>
              <td>NIFTY 25δ skew</td>
              <td>put IV minus call IV at 25 delta</td>
              <td>above +3 vol points puts are bid (hedging demand: <em>fear</em>); below −1 calls are bid over puts (<em>confidence</em>)</td>
            </tr>
            <tr>
              <td>India VIX</td>
              <td>the regime&apos;s reading and percentile</td>
              <td>elevated or extreme by the regime&apos;s own bands is <em>fear</em>; under the 20th percentile is <em>confidence</em>, with the reminder that a low VIX is not a calm market</td>
            </tr>
            <tr>
              <td>Futures OI build-up breadth</td>
              <td>every F&amp;O stock&apos;s session build-up</td>
              <td>more than 60% of the directional reads are long build-ups: <em>confidence</em>; under 40%: <em>fear</em>. Needs two stored sessions</td>
            </tr>
            <tr>
              <td>Stock IV percentile, median</td>
              <td>each name against its own stored history</td>
              <td>above the 80th: the market is paying for movement (<em>fear</em>); below the 20th (<em>confidence</em>). Needs 20 sessions</td>
            </tr>
            <tr>
              <td>Events priced on the shortlist</td>
              <td>the term-structure event read</td>
              <td>listed, not leaned: a results print inside the near expiry is a fact about those names, not about the mood</td>
            </tr>
            <tr>
              <td>Shortlist news tone</td>
              <td>GDELT, mean 7-day label over covered names</td>
              <td>below −0.2 <em>fear</em>, above +0.2 <em>confidence</em></td>
            </tr>
          </tbody>
        </table>
        <p className="docs__aside">
          Read it as a contrarian would and as a trend-follower would, and notice when
          they disagree. A put-heavy, steep-skew, high-VIX market is a hedged one, which
          is where rallies start; a call-heavy, flat-skew, low-VIX market with longs being
          built everywhere is where they end. Neither is a timing signal on its own, and
          the panel does not pretend to one.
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
            No intraday signals of its own. The live scan re-runs the end-of-day rules
            on a forming bar; it adds no intraday logic, and only the 16:30 scan is
            official.
          </li>
          <li>
            Deals, news, factors, Markets and Arbitrage are context. None of them is an
            input to the shortlist, and none has been tested as a signal.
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
            <strong>07:40 IST — Kite login.</strong> An automated login (TOTP) gets the
            day&apos;s token. After two failed attempts in a day it stops, so a bad
            2FA code cannot lock the account.
          </li>
          <li>
            <strong>09:30–15:30 — live scan</strong> every 15 minutes, with an email
            whenever the provisional list changes. Markets and Arbitrage are live all
            session.
          </li>
          <li>
            <strong>16:30 — daily scan:</strong> <code>kite-sync</code> stores the day&apos;s
            candles, a freshness gate checks they are complete,{' '}
            <code>recompute-scan</code> rebuilds the shortlist and regime (keyed by trade
            date, so a re-run replaces that day), <code>factors</code> recomputes the
            exposures, and the result is emailed.
          </li>
          <li>
            <strong>Hourly — news.</strong> GDELT articles are pulled in around the clock.
          </li>
          <li>
            <strong>Weekdays 19:30 — NSDL flows.</strong> Sectoral liquidity only moves
            when a new FPI fortnight publishes.
          </li>
          <li>
            The primary triggers live on cron-job.org; GitHub&apos;s own schedules are
            backups, and a backup that had to run sends a <em>BACKUP RAN</em> mail. If
            the dashboard shows a <em>stale</em> banner, prices have moved since these
            candidates were computed.
          </li>
        </ol>
      </article>
    </div>
  )
}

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
  { id: 'chart', label: 'Reading the chart' },
  { id: 'shapes', label: 'Trendlines and patterns' },
  { id: 'volume', label: 'Reading the volume pane' },
  { id: 'levels', label: 'Support and resistance' },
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
        <p className="docs__aside">
          &quot;Full page&quot; opens the same chart at its own URL, which is the
          shareable link.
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
          <strong>The scale is capped at five times that median, not set by the
          tallest bar.</strong> Left to scale itself, the pane is governed by its
          single biggest day — and across the names on this list the largest bar runs
          40 to 115 times the typical one. Every ordinary session then renders as a
          line a pixel or two high, and the pane becomes unreadable for every day
          except the outlier.
        </p>
        <p>
          Because the cap is a fixed multiple, the median line sits at the same height
          on every chart. Comparing two names is then a matter of looking at them,
          rather than reading two different axes.
        </p>
        <p className="docs__aside">
          <strong>Amber bars are clipped</strong> — they ran off the top of the scale,
          and the note under the chart says how many. This is a real loss of
          information and it is marked rather than hidden: a clipped bar that looked
          merely tall would be the scale misrepresenting the day. Zooming into a quiet
          stretch still rescales normally; the cap only ever prevents one spike from
          flattening everything else.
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

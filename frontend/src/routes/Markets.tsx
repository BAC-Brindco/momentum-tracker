import { useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError, type MacroBoard, type MacroIntraday, type MacroRow } from '../lib/api'
import { ErrorBox, Loading } from '../components/States'
import { num } from '../lib/format'

// MARKETS — NIFTY 50, SENSEX, USD/INR, gold, S&P 500, Brent. Kite only.
//
// TWO NON-KITE TILES, AND THEY SAY SO ON THE TILE
// Kite carries Indian venues only. The S&P 500 (index + E-mini) and ICE Brent come
// from two outside feeds each, because Kite's stand-ins (an INR ETF trading at a
// premium; WTI-based MCX crude) were wrong by too much. See momentum/macro.py and
// global_feed.py. The tags and notes sit on the tile itself
// rather than in a footnote, because a number is read without its footnote.
//
// TWO POLLS AT TWO SPEEDS
// The board is one /quote call shared by every viewer for 2s, so it polls every 3s
// while any venue is open. The intraday lines are six historical calls cached for a
// minute server-side, so polling them faster would only fetch the same answer.
// MCX trades until 23:30/23:55, so "open" is per venue, and the page keeps polling
// into the evening for gold and crude after NSE has shut.

const DECIMALS: Record<string, number> = { usdinr: 4, gold: 0, brent: 2 }

function usePoll<T>(fn: () => Promise<T>, everyMs: (v: T | null) => number) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<ApiError | Error | null>(null)
  const timer = useRef<number | null>(null)
  useEffect(() => {
    let alive = true
    let last: T | null = null
    const once = async () => {
      try {
        last = await fn()
        if (!alive) return
        setData(last)
        setError(null)
      } catch (e) {
        if (!alive) return
        setError(e instanceof Error ? e : new Error(String(e)))
      }
      if (alive) timer.current = window.setTimeout(once, everyMs(last))
    }
    once()
    return () => {
      alive = false
      if (timer.current) window.clearTimeout(timer.current)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  return { data, error }
}

function signed(v: number | null | undefined, d: number): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${num(v, d)}`
}

function tone(v: number | null | undefined): string {
  if (!v) return 'mkt__chg--flat'
  return v > 0 ? 'mkt__chg--up' : 'mkt__chg--down'
}

const W = 300
const H = 64
const PAD = 3

/** Today's 5-minute closes with yesterday's close as a dashed reference. Scaled to
 * include the reference, so "above or below the close" is read from position. */
function IntradayLine({
  closes,
  prev,
  ltp,
}: {
  closes: number[] | undefined
  prev: number | null
  ltp: number | null
}) {
  const g = useMemo(() => {
    if (!closes || closes.length < 2) return null
    const v = ltp !== null ? [...closes.slice(0, -1), ltp] : closes
    const all = prev ? [...v, prev] : v
    const lo = Math.min(...all)
    const hi = Math.max(...all)
    const span = hi - lo || 1
    const y = (p: number) => PAD + (H - PAD * 2) * (1 - (p - lo) / span)
    const pts = v.map((p, i) => `${(PAD + (i / (v.length - 1)) * (W - PAD * 2)).toFixed(1)},${y(p).toFixed(1)}`)
    return { line: pts.join(' '), base: prev ? y(prev) : null, up: prev ? v[v.length - 1] >= prev : true }
  }, [closes, prev, ltp])
  if (!g) return <div className="mkt__spark mkt__spark--empty">no intraday bars yet</div>
  return (
    <svg className="mkt__spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden>
      {g.base !== null && (
        <line x1={0} x2={W} y1={g.base} y2={g.base} className="mkt__base" vectorEffect="non-scaling-stroke" />
      )}
      <polyline
        points={g.line}
        className={g.up ? 'mkt__line mkt__line--up' : 'mkt__line mkt__line--down'}
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  )
}

/** Where the last price sits in today's low–high range. */
function RangeBar({ low, high, ltp, d }: { low: number | null; high: number | null; ltp: number | null; d: number }) {
  if (low === null || high === null || ltp === null || high <= low) return null
  const at = Math.min(1, Math.max(0, (ltp - low) / (high - low)))
  return (
    <div className="mkt__range" title="Today's low – high, with the last price marked">
      <span>{num(low, d)}</span>
      <div className="mkt__rangetrack">
        <div className="mkt__rangedot" style={{ left: `${at * 100}%` }} />
      </div>
      <span>{num(high, d)}</span>
    </div>
  )
}

type Series = MacroIntraday['series'][string] | undefined

function Tile({ r, series }: { r: MacroRow; series: Series }) {
  const inrD = DECIMALS[r.key] ?? 2
  const usd = r.usd
  // USD-headline tiles (S&P, Brent) lead with the dollar figure and chart it; the
  // rupee quote they were derived from drops to the second line. Gold is the reverse:
  // the MCX rupee price is the traded one, the $/oz a conversion.
  const lead = usd?.headline
    ? { v: usd.ltp, chg: usd.change, pct: usd.change_pct, d: usd.decimals, cur: '$', unit: usd.unit,
        prev: usd.prev_close, low: usd.low, high: usd.high,
        closes: series?.close_usd?.filter((x): x is number => x !== null) }
    : { v: r.ltp, chg: r.change, pct: r.change_pct, d: inrD, cur: r.currency === 'USD' && r.unit !== 'pts' ? '$' : '', unit: r.unit,
        prev: r.prev_close, low: r.low, high: r.high, closes: series?.close }
  const alt = r.alt
  const second = alt
    ? { v: alt.ltp, chg: alt.change, pct: alt.change_pct, d: 2, cur: '', unit: alt.label,
        title: `CME E-mini S&P 500 future, ${alt.session === 'open' ? 'trading now' : 'session shut'}` +
          (alt.disagree ? '; its two feeds differ by more than 0.75%' : '') +
          (alt.stale ? '; STALE, both feeds failed' : '') }
    : usd
    ? usd.headline
      ? { v: r.ltp, chg: r.change, pct: r.change_pct, d: inrD, cur: '₹', unit: r.unit.replace('₹', '') }
      : { v: usd.ltp, chg: usd.change, pct: usd.change_pct, d: usd.decimals, cur: '$', unit: usd.unit }
    : null
  return (
    <article className="mkt panel">
      <header className="mkt__head">
        <span className="mkt__label">{r.label}</span>
        {r.proxy && (
          <span className="tag tag--warn" title={r.note ?? undefined}>
            proxy
          </span>
        )}
        {r.stale && (
          <span className="tag tag--warn" title="Both feeds failed; the last good quote is shown">
            stale
          </span>
        )}
        {r.disagree && (
          <span className="tag tag--warn" title="The two feeds differ by more than 0.75%">
            sources differ
          </span>
        )}
        <span
          className={`mkt__dot mkt__dot--${r.session}`}
          title={r.session === 'open' ? 'Venue open' : 'Venue closed — last traded price'}
        />
      </header>

      {r.ltp === null && r.error && <div className="mkt__err">{r.error}</div>}

      <div className="mkt__value">
        {lead.cur}
        {num(lead.v, lead.d)}
        <span className="mkt__unit">{lead.unit}</span>
      </div>
      <div className={`mkt__chg ${tone(lead.chg)}`}>
        {signed(lead.chg, lead.d)} ({signed(lead.pct, 2)}%)
      </div>

      {second && (
        <div
          className="mkt__alt"
          title={
            second.title ??
            "USD figures are the rupee quote divided by the live USD/INR future; yesterday's close uses yesterday's USD/INR."
          }
        >
          <span className="mkt__altval">
            {second.cur}
            {num(second.v, second.d)}
          </span>
          <span className="mkt__unit">{second.unit}</span>
          <span className={`mkt__chg ${tone(second.chg)}`}>
            {signed(second.chg, second.d)} ({signed(second.pct, 2)}%)
          </span>
        </div>
      )}

      <IntradayLine closes={lead.closes} prev={lead.prev} ltp={lead.v} />
      <RangeBar low={lead.low} high={lead.high} ltp={lead.v} d={lead.d} />

      <footer className="mkt__foot">
        <span>{r.instrument ?? '—'}</span>
        {r.expiry && <span>exp {r.expiry}</span>}
        {r.last_trade_time && <span>{r.last_trade_time.slice(11, 19)}</span>}
        <span>prev {lead.cur}{num(lead.prev, lead.d)}</span>
      </footer>
      {r.note && (
        <div
          className={`mkt__note${r.source !== 'kite' && !r.stale && !r.disagree ? ' mkt__note--info' : ''}`}
        >
          {r.note}
        </div>
      )}
    </article>
  )
}

export default function Markets() {
  const board = usePoll<MacroBoard>(api.macro, (v) => (v?.any_open ? 3_000 : 60_000))
  const spark = usePoll<MacroIntraday>(api.macroIntraday, () => 60_000)

  if (!board.data && board.error) {
    return (
      <section className="panel">
        <header className="panel__head">
          <h2>Markets</h2>
        </header>
        <ErrorBox error={board.error} />
      </section>
    )
  }
  if (!board.data) return <Loading what="markets" />

  const b = board.data
  return (
    <section aria-label="Markets">
      <header className="panel__head mkt__pagehead">
        <h2>Markets</h2>
        <span className="panel__sub">
          Kite · S&P 500 and Brent via CNBC / Yahoo · as of {b.as_of.slice(11, 19)} IST
          {board.error && <> · <span className="mkt__chg--down">refresh failed: {board.error.message}</span></>}
        </span>
      </header>
      <div className="mkt-grid">
        {b.board.map((r) => (
          <Tile key={r.key} r={r} series={spark.data?.series[r.key]} />
        ))}
      </div>
    </section>
  )
}

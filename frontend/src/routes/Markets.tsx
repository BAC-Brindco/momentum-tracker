import { useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError, type MacroBoard, type MacroIntraday, type MacroRow } from '../lib/api'
import { ErrorBox, Loading } from '../components/States'
import { num } from '../lib/format'

// MARKETS — NIFTY 50, SENSEX, USD/INR, gold, S&P 500, Brent. Kite only.
//
// TWO OF SIX TILES ARE PROXIES, AND SAY SO ON THE TILE
// Kite carries Indian venues only. S&P 500 is Mirae's S&P 500 Top 50 ETF and Brent
// is MCX crude (WTI-linked); see momentum/macro.py. The proxy tag and the note sit on
// the tile itself rather than in a footnote, because a number is read without its
// footnote.
//
// TWO POLLS AT TWO SPEEDS
// The board is one /quote call shared by every viewer for 2s, so it polls every 3s
// while any venue is open. The intraday lines are six historical calls cached for a
// minute server-side, so polling them faster would only fetch the same answer.
// MCX trades until 23:30/23:55, so "open" is per venue, and the page keeps polling
// into the evening for gold and crude after NSE has shut.

const DECIMALS: Record<string, number> = { usdinr: 4, gold: 0, brent: 0 }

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
function RangeBar({ r }: { r: MacroRow }) {
  if (r.low === null || r.high === null || r.ltp === null || r.high <= r.low) return null
  const at = Math.min(1, Math.max(0, (r.ltp - r.low) / (r.high - r.low)))
  const d = DECIMALS[r.key] ?? 2
  return (
    <div className="mkt__range" title="Today's low – high, with the last price marked">
      <span>{num(r.low, d)}</span>
      <div className="mkt__rangetrack">
        <div className="mkt__rangedot" style={{ left: `${at * 100}%` }} />
      </div>
      <span>{num(r.high, d)}</span>
    </div>
  )
}

function Tile({ r, closes }: { r: MacroRow; closes: number[] | undefined }) {
  const d = DECIMALS[r.key] ?? 2
  const usd = r.usd_oz
  return (
    <article className="mkt panel">
      <header className="mkt__head">
        <span className="mkt__label">{r.label}</span>
        {r.proxy && (
          <span className="tag tag--warn" title={r.note ?? undefined}>
            proxy
          </span>
        )}
        <span
          className={`mkt__dot mkt__dot--${r.session}`}
          title={r.session === 'open' ? 'Venue open' : 'Venue closed — last traded price'}
        />
      </header>

      <div className="mkt__value">
        {num(r.ltp, d)}
        <span className="mkt__unit">{r.unit}</span>
      </div>
      <div className={`mkt__chg ${tone(r.change)}`}>
        {signed(r.change, d)} ({signed(r.change_pct, 2)}%)
      </div>

      {usd && (
        <div className="mkt__alt" title="Derived: MCX ₹/10g ÷ 10 × 31.1035 g ÷ USD/INR. Includes Indian import duty, so it sits above COMEX.">
          <span className="mkt__altval">${num(usd.ltp, 2)}</span>
          <span className="mkt__unit">/troy oz</span>
          <span className={`mkt__chg ${tone(usd.change)}`}>
            {signed(usd.change, 2)} ({signed(usd.change_pct, 2)}%)
          </span>
        </div>
      )}

      <IntradayLine closes={closes} prev={r.prev_close} ltp={r.ltp} />
      <RangeBar r={r} />

      <footer className="mkt__foot">
        <span>{r.instrument ?? '—'}</span>
        {r.expiry && <span>exp {r.expiry}</span>}
        {r.last_trade_time && <span>{r.last_trade_time.slice(11, 19)}</span>}
        <span>prev {num(r.prev_close, d)}</span>
      </footer>
      {r.note && <div className="mkt__note">{r.note}</div>}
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
          Live from Kite · as of {b.as_of.slice(11, 19)} IST
          {board.error && <> · <span className="mkt__chg--down">refresh failed: {board.error.message}</span></>}
        </span>
      </header>
      <div className="mkt-grid">
        {b.board.map((r) => (
          <Tile key={r.key} r={r} closes={spark.data?.series[r.key]?.close} />
        ))}
      </div>
    </section>
  )
}

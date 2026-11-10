import { crore, num } from '../lib/format'

// The pieces every factor view shares: the Snapshot panel, the Factors screen and the
// dashboard's shortlist tilt. One axis, one bar, one trend line, one number format,
// so a +1.2σ reads the same wherever it appears.
//
// A FIXED ±3σ AXIS. Exposures are winsorised at ±3, so a fixed scale costs nothing at
// the tails and keeps one stock's bar comparable with another's. A scale fitted to
// the largest value would draw a bland +0.4σ edge to edge.
//
// ONE NEUTRAL INK. An exposure has no good side: +2σ Beta or Leverage is a
// description, not a gain. Only returns (idiosyncratic) are coloured, and then always
// with an explicit sign.

export const SCALE = 3

export function sigma(v: number | null | undefined, dp = 2): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `${v >= 0 ? '+' : '−'}${num(Math.abs(v), dp)}σ`
}

export function signedPct(v: number | null | undefined, dp = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `${v >= 0 ? '+' : '−'}${num(Math.abs(v), dp)}%`
}

/** ln-return to a simple % return, which is what a reader expects to see. */
export function lnPct(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return signedPct((Math.exp(v) - 1) * 100, 0)
}

const pctOf = (v: number | null | undefined, dp = 1) =>
  v === null || v === undefined ? '—' : `${num(v, dp)}%`
const x = (v: number | null | undefined, dp = 2) =>
  v === null || v === undefined ? '—' : num(v, dp)
const hundred = (v: number | null | undefined) =>
  v === null || v === undefined ? null : v * 100
const cr = (v: number | null | undefined) => crore(v === null || v === undefined ? null : v * 1e7)

/** The number an exposure came from, in its own units. Short: it sits beside the name. */
export function rawLine(key: string, r: Record<string, number | null | undefined>): string | null {
  switch (key) {
    case 'beta': return `β ${x(r.beta)}`
    case 'resid_vol': return `${pctOf(hundred(r.resid_vol), 0)} ann.`
    case 'volatility': return `β ${x(r.beta)} · ${pctOf(hundred(r.resid_vol), 0)}`
    case 'momentum': return `${lnPct(r.momentum)} 12−1m`
    case 'lt_reversal': return r.lt_reversal == null ? 'needs 5y' : `${lnPct(r.lt_reversal)} 5y−1y`
    case 'liquidity': return `${pctOf(r.turnover_pct, 2)}/day`
    case 'size':
    case 'midcap': return cr(r.mcap_cr)
    case 'value': return r.bp == null ? null : `B/P ${x(r.bp)}`
    case 'valuation': return r.bp == null ? null : `B/P ${x(r.bp)}`
    case 'earnings_yield': return r.ep == null ? null : `E/P ${pctOf(hundred(r.ep), 1)}`
    case 'variability':
      return r.profit_growth_spread == null ? null : `growth spread ${num(r.profit_growth_spread, 0)}pp`
    case 'dividend_yield': return r.dividend_yield == null ? null : pctOf(r.dividend_yield, 2)
    case 'growth': return r.sales_cagr_5y == null ? null : `sales ${pctOf(r.sales_cagr_5y, 0)}/y`
    case 'profitability': return r.roe == null ? null : `ROE ${pctOf(r.roe, 0)}`
    case 'leverage': return r.debt_to_equity == null ? null : `D/E ${x(r.debt_to_equity)}`
    case 'quality': return r.f_score == null ? null : `F ${x(r.f_score, 0)}/9`
    default:
      return key.startsWith('idio_') ? signedPct(r[key], 1) : null
  }
}

/** Bar from zero on the fixed axis, guides at ±1σ and ±2σ, optional peer tick. */
export function FactorTrack({
  v,
  peer = null,
  tone = 'ink',
  range = null,
}: {
  v: number | null | undefined
  peer?: number | null
  tone?: 'ink' | 'gain' | 'loss'
  /** three-month min / median / max, drawn as a thin band under the bar (TLTS's box) */
  range?: { min: number; median: number; max: number } | null
}) {
  const clamp = (n: number) => Math.max(-SCALE, Math.min(SCALE, n))
  const has = v !== null && v !== undefined && Number.isFinite(v)
  const w = has ? (Math.abs(clamp(v as number)) / SCALE) * 50 : 0
  const at = (n: number) => 50 + (clamp(n) / SCALE) * 50
  return (
    <span className="ftrack" aria-hidden="true">
      {[-2, -1, 1, 2].map((g) => (
        <span key={g} className="ftrack__guide" style={{ left: `${50 + (g / SCALE) * 50}%` }} />
      ))}
      {range && (
        <>
          <span className="ftrack__range"
                style={{ left: `${at(range.min)}%`, width: `${Math.max(at(range.max) - at(range.min), 0.6)}%` }} />
          <span className="ftrack__median" style={{ left: `${at(range.median)}%` }} />
        </>
      )}
      {has && (
        <span
          className={`ftrack__bar ftrack__bar--${tone}`}
          style={(v as number) >= 0 ? { left: '50%', width: `${w}%` } : { right: '50%', width: `${w}%` }}
        />
      )}
      {peer !== null && peer !== undefined && Number.isFinite(peer) && (
        <span className="ftrack__peer" style={{ left: `${50 + (clamp(peer) / SCALE) * 50}%` }} />
      )}
    </span>
  )
}

/** Exposure history on the same fixed ±3σ axis as the bar. Blank under two points. */
export function FactorTrend({
  values,
  width = 88,
  height = 20,
}: {
  values: (number | null)[]
  width?: number
  height?: number
}) {
  const pts = values
    .map((v, i) => (v === null || !Number.isFinite(v) ? null : ([i, v] as const)))
    .filter((p): p is readonly [number, number] => p !== null)
  if (pts.length < 2) return <span className="ftrend ftrend--empty" style={{ width }} />
  const n = values.length - 1 || 1
  const y = (v: number) => height / 2 - (Math.max(-SCALE, Math.min(SCALE, v)) / SCALE) * (height / 2 - 1)
  const d = pts.map(([i, v]) => `${((i / n) * width).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  const [li, lv] = pts[pts.length - 1]
  return (
    <svg className="ftrend" width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      <line x1="0" x2={width} y1={height / 2} y2={height / 2} className="ftrend__axis" />
      <polyline points={d} className="ftrend__line" />
      <circle cx={(li / n) * width} cy={y(lv)} r="1.8" className="ftrend__dot" />
    </svg>
  )
}

export const GROUP_TITLES: Record<string, string> = {
  style: 'Style',
  fundamental: 'Fundamental',
  idio: 'Idiosyncratic return',
}

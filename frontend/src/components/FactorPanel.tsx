import type { FactorBlock, FactorExposure } from '../lib/api'
import { crore, dateLabel, num, pctile } from '../lib/format'

// STYLE FACTOR EXPOSURES, after Bloomberg TLTS.
//
// WHY NOT DivergingBars
// That component colours by sign because its values are flows and returns, where
// right-of-zero is good news. An exposure has no good side: +2σ Leverage or +2σ
// Beta is a description, not a gain. So the bars here are one neutral ink, and only
// the idiosyncratic RETURNS (which are returns) carry gain/loss colour.
//
// A FIXED ±3σ SCALE
// DivergingBars scales to its largest value. Here that would draw a +0.4σ bar edge
// to edge on a bland stock, and the exposures are winsorised at ±3 anyway, so a
// fixed axis keeps one stock's page comparable with another's.
//
// THE TICK IS THE PEER GROUP'S cap-weighted average, so the bar answers "how
// different from the market" and the tick "how different from its own industry",
// which is what TLTS's peer comparison is for.

const SCALE = 3
const GROUPS: { key: FactorExposure['group']; title: string; note: string }[] = [
  { key: 'style', title: 'Style', note: 'price and volume, point-in-time' },
  { key: 'fundamental', title: 'Fundamental', note: 'Screener snapshot' },
  { key: 'idio', title: 'Idiosyncratic return', note: 'net of market and peer group' },
]

export function sigma(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  return `${v >= 0 ? '+' : '−'}${num(Math.abs(v), 2)}σ`
}

function signedPctPts(v: number | null | undefined, dp = 1): string {
  if (v === null || v === undefined) return '—'
  return `${v >= 0 ? '+' : '−'}${num(Math.abs(v), dp)}%`
}

/** ln-return to a simple % return, which is what a reader expects to see. */
function lnPct(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  return signedPctPts((Math.exp(v) - 1) * 100)
}

/** The number each exposure came from, in its own units. */
function rawLine(key: string, r: Record<string, number | null>): string | null {
  const p = (v: number | null | undefined, dp = 1) =>
    v === null || v === undefined ? '—' : `${num(v, dp)}%`
  const x = (v: number | null | undefined, dp = 2) =>
    v === null || v === undefined ? '—' : num(v, dp)
  const h = (v: number | null | undefined) => (v === null || v === undefined ? null : v * 100)
  switch (key) {
    case 'beta': return `β ${x(r.beta)}`
    case 'resid_vol': return `${p(h(r.resid_vol))} annualised`
    case 'volatility': return `β ${x(r.beta)}, residual ${p(h(r.resid_vol))}`
    case 'momentum': return `${lnPct(r.momentum)} (12m − 1m)`
    case 'lt_reversal': return r.lt_reversal == null ? 'needs five years of prices' : `${lnPct(r.lt_reversal)} (5y − 1y)`
    case 'liquidity': return `turnover ${p(r.turnover_pct, 2)}/day`
    case 'size':
    case 'midcap': return `market cap ${crore(r.mcap_cr == null ? null : r.mcap_cr * 1e7)}`
    case 'value': return `B/P ${x(r.bp)}, E/P ${p(h(r.ep))}, S/P ${x(r.sp)}`
    case 'dividend_yield': return `yield ${p(r.dividend_yield, 2)}`
    case 'growth': return `5y sales CAGR ${p(r.sales_cagr_5y)}, profit ${p(r.profit_cagr_5y)}`
    case 'profitability': return `ROE ${p(r.roe)}, ROA ${p(r.roa)}, margin ${p(r.net_margin)}`
    case 'leverage': return r.debt_to_equity == null ? 'n/a for lenders' : `D/E ${x(r.debt_to_equity)}`
    case 'quality': return `F-score ${x(r.f_score, 0)}/9`
    default:
      return key.startsWith('idio_') ? `${signedPctPts(r[key], 2)} stock-specific` : null
  }
}

function Track({ v, peer }: { v: number | null; peer: number | null }) {
  const clamp = (n: number) => Math.max(-SCALE, Math.min(SCALE, n))
  const w = v === null ? 0 : (Math.abs(clamp(v)) / SCALE) * 50
  return (
    <span className="ftrack" aria-hidden="true">
      {v !== null && (
        <span
          className="ftrack__bar"
          style={v >= 0 ? { left: '50%', width: `${w}%` } : { right: '50%', width: `${w}%` }}
        />
      )}
      {peer !== null && (
        <span className="ftrack__peer" style={{ left: `${50 + (clamp(peer) / SCALE) * 50}%` }} />
      )}
    </span>
  )
}

/** Inline exposure history, on the same fixed ±3σ axis as the bar. */
function Trend({ values }: { values: (number | null)[] }) {
  const W = 72
  const H = 18
  const pts = values
    .map((v, i) => (v === null ? null : [i, v] as const))
    .filter((p): p is readonly [number, number] => p !== null)
  if (pts.length < 2) return <span className="ftrend" />
  const n = values.length - 1 || 1
  const y = (v: number) => H / 2 - (Math.max(-SCALE, Math.min(SCALE, v)) / SCALE) * (H / 2 - 1)
  const d = pts.map(([i, v]) => `${((i / n) * W).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  return (
    <svg className="ftrend" width={W} height={H} viewBox={`0 0 ${W} ${H}`} aria-hidden="true">
      <line x1="0" x2={W} y1={H / 2} y2={H / 2} className="ftrend__axis" />
      <polyline points={d} className="ftrend__line" />
    </svg>
  )
}

export default function FactorPanel({ f }: { f: FactorBlock | null | undefined }) {
  if (!f) {
    return (
      <section className="panel fpanel">
        <div className="panel__head">
          <h2>Factor exposures</h2>
        </div>
        <p className="panel-note">
          Not computed for this name. Exposures cover the scan's gated universe (verified,
          above the ADV and price floors) and are built after each day's scan.
        </p>
      </section>
    )
  }
  const raw = f.raw ?? {}
  return (
    <section className="panel fpanel">
      <div className="panel__head">
        <h2>Factor exposures</h2>
        <span className="panel__sub">
          σ vs the cap-weighted universe (0 = market) · tick = {f.peer_group ?? 'peers'} average
          ({f.peer_count} names) · {dateLabel(f.as_of)}
        </span>
      </div>
      <div role="table" aria-label="Factor exposures">
        <div className="frow frow--head" role="row">
          <span role="columnheader">Factor</span>
          <span role="columnheader" className="frow__axis">
            <span>−3σ</span><span>0</span><span>+3σ</span>
          </span>
          <span role="columnheader">Stock</span>
          <span role="columnheader">Peers</span>
          <span role="columnheader">Peer %ile</span>
          <span role="columnheader">6M</span>
        </div>
        {GROUPS.map((g) => {
          const rows = f.factors.filter((x) => x.group === g.key)
          return (
            <div key={g.key} role="rowgroup">
              <div className="frow frow--group" role="row">
                <span role="cell">{g.title}</span>
                <span role="cell" className="muted">{g.note}</span>
              </div>
              {rows.map((x) => {
                const line = rawLine(x.key, raw)
                const idio = x.group === 'idio'
                const rv = idio ? raw[x.key] : null
                return (
                  <div
                    className="frow"
                    role="row"
                    key={x.key}
                    title={`${x.definition}${line ? `\n${line}` : ''}`}
                  >
                    <span className="frow__name" role="cell">
                      {x.label}
                      {line && <span className="frow__raw">{line}</span>}
                    </span>
                    <span role="cell"><Track v={x.exposure} peer={x.peer_mean} /></span>
                    <span
                      role="cell"
                      className={`frow__value${
                        idio && rv != null ? (rv >= 0 ? ' frow__value--gain' : ' frow__value--loss') : ''
                      }`}
                    >
                      {sigma(x.exposure)}
                    </span>
                    <span role="cell" className="frow__value frow__value--muted">
                      {sigma(x.peer_mean)}
                    </span>
                    <span role="cell" className="frow__value frow__value--muted">
                      {x.peer_pctile === null ? '—' : pctile(x.peer_pctile)}
                    </span>
                    <span role="cell">
                      <Trend values={f.history.series[x.key] ?? []} />
                    </span>
                  </div>
                )
              })}
            </div>
          )
        })}
      </div>
      <p className="panel-note">
        Definitions follow Bloomberg TLTS / MAC3 where the data allows. Betas and idiosyncratic
        returns are against {f.market}. Fundamentals are a Screener snapshot
        {f.fundamentals_as_of ? ` as of ${dateLabel(f.fundamentals_as_of)}` : ''}, not
        point-in-time. No bid-ask spread (liquidity), forward estimates (value, growth) or
        earnings variability (quality: F-score stands in). Leverage is not computed for lenders.
      </p>
    </section>
  )
}

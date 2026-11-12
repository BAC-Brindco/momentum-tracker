import { useMemo, useState, type CSSProperties } from 'react'
import type { StrikeProfile } from '../lib/api'
import { dateLabel, inr, num, shares } from '../lib/format'

// POSITIONING BY STRIKE, after Vtrender's "Spectrum": option open interest put on the
// price axis so the walls, their change and the net pressure can be read against where
// price is. Three columns per strike, strikes descending like a price axis:
//
//   OI        put OI growing leftwards (green), call OI growing rightwards (red), so
//             the two walls face each other across the strike column, with the session's
//             OI change drawn as a darker inner bar
//   net       call OI minus put OI: positive is call-heavy (writers capping),
//             negative is put-heavy (writers supporting)
//   gamma     this project's gamma density -- rupees of delta that appear per 1% move
//             at that strike, from OI x Black-76 gamma -- the hedging pull. Vtrender
//             publishes no formula for its gamma density; this one is ours.
//
// Daily snapshot, not intraday: the change column is against the last stored session.
// Spot, max pain and the gamma peak are marked on the strike column.

function contracts(units: number | null, lot: number | null): string {
  if (units === null || !lot) return '—'
  return shares(units / lot)
}

function signed(units: number | null, lot: number | null): string {
  if (units === null || !lot) return ''
  const c = Math.round(units / lot)
  if (c === 0) return '0'
  return `${c > 0 ? '+' : '−'}${shares(Math.abs(c))}`
}

export default function OiProfile({ p, symbol }: { p: StrikeProfile; symbol: string | null }) {
  const [all, setAll] = useState(false)
  const rows = useMemo(() => {
    const sorted = [...p.strikes].sort((a, b) => b.strike - a.strike)
    if (all) return sorted
    // Around the money: strikes within ±8% of spot, at least 12 rows.
    const near = sorted.filter((r) => Math.abs(r.strike / p.spot - 1) <= 0.08)
    if (near.length >= 12) return near
    const i = sorted.findIndex((r) => r.strike <= p.spot)
    return sorted.slice(Math.max(0, i - 7), i + 7)
  }, [p, all])

  const maxOi = Math.max(1, ...rows.map((r) => Math.max(r.call_oi, r.put_oi)))
  const maxNet = Math.max(1, ...rows.map((r) => Math.abs(r.net_oi)))
  const maxG = Math.max(1, ...rows.map((r) => r.gamma_density ?? 0))
  const hasChg = rows.some((r) => r.call_chg !== null || r.put_chg !== null)
  const lean = p.gamma_lean_above
  // Where spot sits between two listed strikes, so the marker lands between rows.
  const spotIdx = rows.findIndex((r) => r.strike <= p.spot)

  return (
    <section className="panel oip">
      <header className="panel__head">
        <h2>Positioning by strike</h2>
        <span className="panel__sub">
          {symbol ?? ''} · {dateLabel(p.expiry)} expiry · stored {dateLabel(p.trade_date)}
          {p.prev_date ? ` · change vs ${dateLabel(p.prev_date)}` : ' · no prior session, so no change yet'} ·
          OI in contracts (lot {p.lot ?? '—'})
        </span>
        <button type="button" className="chip" onClick={() => setAll((v) => !v)}>
          {all ? 'Around the money' : `All ${p.strikes.length} strikes`}
        </button>
      </header>

      <div className="oip__kpis">
        <span><b>Spot</b> {inr(p.spot, 2)}</span>
        <span><b>Put wall</b> {inr(p.put_wall, 0)}</span>
        <span><b>Call wall</b> {inr(p.call_wall, 0)}</span>
        <span><b>Max pain</b> {inr(p.max_pain, 0)}</span>
        <span><b>Gamma peak</b> {inr(p.gamma_peak, 0)}</span>
        <span>
          <b>Gamma lean</b>{' '}
          {lean === null ? '—' : `${Math.round(100 * lean)}% above spot`}
          {lean !== null && (lean > 0.6 ? ' (pull is upward)' : lean < 0.4 ? ' (pull is downward)' : ' (balanced)')}
        </span>
      </div>

      <div className="oip__grid" role="table" aria-label="Open interest by strike">
        <div className="oip__row oip__row--head" role="row">
          <span role="columnheader" className="oip__h oip__h--put">Put OI</span>
          <span role="columnheader" className="oip__h oip__h--strike">Strike</span>
          <span role="columnheader" className="oip__h oip__h--call">Call OI</span>
          <span role="columnheader" className="oip__h" title="Call OI minus put OI">Net</span>
          <span role="columnheader" className="oip__h" title="OI × gamma × F² / 100: rupees of delta per 1% move">Gamma</span>
        </div>
        {rows.map((r, i) => {
          const isWallP = r.strike === p.put_wall
          const isWallC = r.strike === p.call_wall
          const isPain = r.strike === p.max_pain
          const isPeak = r.strike === p.gamma_peak
          const marks = [isPain ? 'pain' : null, isPeak ? 'γ' : null].filter(Boolean).join(' ')
          return (
            <div
              key={r.strike}
              className={`oip__row${i === spotIdx ? ' oip__row--spot' : ''}`}
              role="row"
              title={`${num(r.strike, 0)}: ${contracts(r.put_oi, p.lot)} puts, ${contracts(r.call_oi, p.lot)} calls${hasChg ? ` (${signed(r.put_chg, p.lot)} / ${signed(r.call_chg, p.lot)} on the session)` : ''}`}
            >
              <span role="cell" className="oip__cell oip__cell--put">
                <span className={`oip__bar oip__bar--put${isWallP ? ' oip__bar--wall' : ''}`} style={{ width: `${(100 * r.put_oi) / maxOi}%` }} aria-hidden />
                {r.put_chg !== null && r.put_chg !== 0 && (
                  <span className={`oip__chg oip__chg--put ${r.put_chg > 0 ? 'oip__chg--up' : 'oip__chg--down'}`} style={{ width: `${(100 * Math.abs(r.put_chg)) / maxOi}%` }} aria-hidden />
                )}
                <span className="oip__txt">{contracts(r.put_oi, p.lot)}{hasChg && <em>{signed(r.put_chg, p.lot)}</em>}</span>
              </span>
              <span role="cell" className={`oip__strike${isWallP || isWallC ? ' oip__strike--wall' : ''}`}>
                {num(r.strike, 0)}
                {marks && <small>{marks}</small>}
              </span>
              <span role="cell" className="oip__cell oip__cell--call">
                <span className={`oip__bar oip__bar--call${isWallC ? ' oip__bar--wall' : ''}`} style={{ width: `${(100 * r.call_oi) / maxOi}%` }} aria-hidden />
                {r.call_chg !== null && r.call_chg !== 0 && (
                  <span className={`oip__chg oip__chg--call ${r.call_chg > 0 ? 'oip__chg--up' : 'oip__chg--down'}`} style={{ width: `${(100 * Math.abs(r.call_chg)) / maxOi}%` }} aria-hidden />
                )}
                <span className="oip__txt">{hasChg && <em>{signed(r.call_chg, p.lot)}</em>}{contracts(r.call_oi, p.lot)}</span>
              </span>
              <span role="cell" className="oip__cell oip__cell--net">
                <span className={`oip__net ${r.net_oi >= 0 ? 'oip__net--call' : 'oip__net--put'}`} style={{ width: `${(50 * Math.abs(r.net_oi)) / maxNet}%`, [r.net_oi >= 0 ? 'left' : 'right']: '50%' } as CSSProperties} aria-hidden />
              </span>
              <span role="cell" className="oip__cell oip__cell--gamma">
                <span className="oip__gamma" style={{ width: `${(100 * (r.gamma_density ?? 0)) / maxG}%` }} aria-hidden />
              </span>
            </div>
          )
        })}
      </div>
      <div className="table-foot oip__note">
        Put wall and call wall are the strikes carrying the most open interest; a wall is where writers
        are defending, not automatic support or resistance, and a wall that is unwinding (darker inner
        bar shrinking) is a weakening defence. Net is call minus put OI. Gamma density is this
        project&apos;s construction: open interest × Black-76 gamma × F²/100, the rupee delta that
        hedgers must trade per 1% move at each strike; its lean says which side of spot the pull sits.
      </div>
    </section>
  )
}

import { useEffect, useState } from 'react'
import { api, type SectorFlows as Flows } from '../lib/api'
import SectorFlowChart from './SectorFlowChart'
import { num } from '../lib/format'

// SECTORAL LIQUIDITY — second on the page, under the regime strip and above the
// shortlist.
//
// The page reads top-down: the market call, then where money is going, then the
// names. That order is deliberate -- the regime sets the size multiplier the
// shortlist uses, and these flows are the independent check on the shortlist's
// sector column, which is computed from PRICE alone. A sector topping the momentum
// ranking while foreign investors sold it is a different proposition from one where
// price and flow agree.
//
// Each card opens a 60-fortnight history chart, because one fortnight is a data
// point and a two-year run is a trend -- and only the second is worth allocating on.
//
// TWO LABELS THAT ARE NOT DECORATION
//   * "fortnightly" — NSDL publishes FPI sector flows per half-month period, not
//     daily. The period label is shown because reading a two-week-old fortnight as
//     today's flow is the obvious misuse.
//   * "market-wide" on DII — NSDL reports DII by institution type and the exchanges
//     publish an aggregate; no sector attribution exists anywhere in the source. It
//     is shown as market context, never as a sector number.

export default function SectorFlows({ sectors }: { sectors?: string[] }) {
  const [f, setF] = useState<Flows | null>(null)
  const [err, setErr] = useState<string | null>(null)
  // Which sector's history is open. Single-open: the chart is full width, and
  // fetching one 60-point series at a time keeps the panel responsive.
  const [open, setOpen] = useState<string | null>(null)

  useEffect(() => {
    api
      .flows()
      .then(setF)
      .catch((e) => setErr(String(e?.message ?? e)))
  }, [])

  if (err) return null // never let a flows outage break the dashboard
  if (!f) return null
  if (!f.available) {
    return (
      <section className="panel flows" id="flows">
        <header className="panel__head">
          <h2>Sectoral liquidity</h2>
          <div className="panel__sub">not loaded</div>
        </header>
        <div className="flows__empty">
          FPI/DII flows have not been snapshotted yet. Run{' '}
          <code>momentum load-flows</code>.
        </div>
      </section>
    )
  }

  const held = new Set(sectors ?? [])
  const max = Math.max(1, ...f.sectors.map((s) => Math.abs(s.net_inr_cr ?? 0)))

  return (
    <section className="panel flows" id="flows">
      <header className="panel__head">
        <h2>Sectoral liquidity</h2>
        <div className="panel__sub">
          FPI net investment · <strong>{f.period_label}</strong> ·{' '}
          <span title="NSDL publishes sector-level FPI flows per half-month period, not daily.">
            fortnightly
          </span>
          {f.unmapped_nsdl_sectors > 0 && (
            <>
              {' '}· {f.unmapped_nsdl_sectors} NSDL sector(s) unmapped
            </>
          )}
        </div>
      </header>

      <div className="flows__grid">
        {f.sectors.map((s) => {
          const v = s.net_inr_cr ?? 0
          const pos = v >= 0
          const w = (Math.abs(v) / max) * 100
          return (
            <button
              key={s.sector}
              type="button"
              className={
                'flow' +
                (held.has(s.sector) ? ' flow--held' : '') +
                (open === s.sector ? ' flow--open' : '')
              }
              onClick={() => setOpen(open === s.sector ? null : s.sector)}
              title={
                open === s.sector
                  ? 'Hide flow history'
                  : `Show ${s.sector} fortnightly flow history`
              }
            >
              <div className="flow__head">
                <span className="flow__name">
                  <span className={`disc${open === s.sector ? ' disc--open' : ''}`}>▸</span>
                  {s.sector}
                  {held.has(s.sector) && (
                    <span className="flow__dot" title="You hold candidates in this sector" />
                  )}
                </span>
                <span className={`flow__value ${pos ? 'gain' : 'loss'}`}>
                  {pos ? '+' : '−'}₹{num(Math.abs(v), 0)} cr
                </span>
              </div>
              <div className="flow__bar">
                <div
                  className={`flow__fill flow__fill--${pos ? 'pos' : 'neg'}`}
                  style={{ width: `${w}%` }}
                />
              </div>
              {s.direction && (
                <div className={`flow__dir flow__dir--${s.direction}`}>
                  {s.direction === 'improving' ? '▲' : s.direction === 'deteriorating' ? '▼' : '■'}{' '}
                  {s.direction} vs prior fortnight
                </div>
              )}
            </button>
          )
        })}
      </div>

      {/* Full width, below the grid, so the chart is wide enough for ~60 fortnights
          instead of squeezed into one card's column. */}
      {open && (
        <div className="flows__drill">
          <div className="flows__drillhead">
            <span>{open} — fortnightly FPI net investment</span>
            <button className="btn btn--ghost" onClick={() => setOpen(null)}>
              Close
            </button>
          </div>
          <SectorFlowChart sector={open} />
        </div>
      )}

      {f.market && f.market.length > 0 && (
        <div className="flows__market">
          {f.market.map((m) => (
            <span key={m.investor} className="flows__market-item">
              <span className="flows__market-label">{m.investor} 20-day net</span>
              <span
                className={`flows__market-value ${
                  (m.net_20d_inr_cr ?? 0) >= 0 ? 'gain' : 'loss'
                }`}
              >
                {(m.net_20d_inr_cr ?? 0) >= 0 ? '+' : '−'}₹
                {num(Math.abs(m.net_20d_inr_cr ?? 0), 0)} cr
              </span>
              <span className="flows__market-scope" title={f.notes?.dii}>
                {m.scope}
              </span>
            </span>
          ))}
          <span className="flows__note">
            Negative is net selling. Sector figures are FPI only — DII has no sector
            breakdown in the source.
          </span>
        </div>
      )}
    </section>
  )
}

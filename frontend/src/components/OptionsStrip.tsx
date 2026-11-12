import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type Buildup, type OptionsBoard, type OptionsHedge } from '../lib/api'
import { dateLabel, inr, num, pct } from '../lib/format'
import { Kpi } from './Kpi'
import { BUILDUP_TONE } from './OptionsPanel'

// WHAT THE OPTION MARKET SAYS ABOUT THE LIST, on the dashboard. Four cards: the
// index's priced move for the week, how the shortlist's futures OI is being built,
// which shortlisted names have an event priced before expiry, and what a put under
// the book costs today. All from the stored sweep (momentum options), so it costs
// one query, not a Kite call, and the Options page has the detail.

export default function OptionsStrip() {
  const [b, setB] = useState<OptionsBoard | null>(null)
  const [h, setH] = useState<OptionsHedge | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    Promise.all([api.optionsBoard(), api.optionsHedge().catch(() => null)])
      .then(([board, hedge]) => {
        setB(board)
        setH(hedge)
      })
      .catch(() => setFailed(true))
  }, [])

  if (failed || !b || !b.available || !b.summary) return null

  const nifty = b.indices.find((r) => r.name === 'NIFTY')
  const listed = b.rows.filter((r) => r.shortlist_rank !== null && r.shortlist_rank !== undefined)
  const counts: Partial<Record<Buildup, number>> = {}
  for (const r of listed) if (r.buildup) counts[r.buildup] = (counts[r.buildup] ?? 0) + 1
  const lead = (Object.entries(counts) as Array<[Buildup, number]>).sort((x, y) => y[1] - x[1])[0]
  const events = listed.filter((r) => r.event_flag)
  const put = h?.available ? h.atm_put : null

  return (
    <section className="panel optstrip" id="options">
      <header className="panel__head">
        <h2>Options read</h2>
        <div className="panel__sub">
          {listed.length} of {b.summary.shortlist_size} shortlisted names have listed options · chain as of{' '}
          {dateLabel(b.as_of)}{b.summary.intraday ? ' (intraday)' : ''} ·{' '}
          <Link to="/options">options screen</Link>
        </div>
      </header>
      <div className="opt__kpis">
        <Kpi
          label={nifty ? `NIFTY move to ${dateLabel(nifty.near_expiry)}` : 'NIFTY move'}
          value={nifty?.near_move_pct ? `±${(nifty.near_move_pct * 100).toFixed(2)}%` : '—'}
          sub={nifty ? `ATM IV ${nifty.near_atm_iv ? (100 * nifty.near_atm_iv).toFixed(1) : '—'}% · PCR ${num(nifty.near_pcr_oi, 2)} · max pain ${inr(nifty.near_max_pain, 0)}` : 'no index chain stored'}
        />
        <Kpi
          label="Shortlist futures OI"
          value={lead ? `${lead[1]} ${b.labels?.[lead[0]]?.toLowerCase() ?? lead[0]}` : '—'}
          sub={
            listed.length
              ? (Object.entries(counts) as Array<[Buildup, number]>)
                  .filter(([k]) => !lead || k !== lead[0])
                  .map(([k, n]) => `${n} ${(b.labels?.[k] ?? k).toLowerCase()}`)
                  .join(' · ') || 'the rest unread'
              : 'no shortlisted name has futures'
          }
          tone={lead ? BUILDUP_TONE[lead[0]] : 'muted'}
        />
        <Kpi
          label="Events priced on the list"
          value={String(events.length)}
          sub={
            events.length
              ? events
                  .slice(0, 4)
                  .map((r) => `${r.name} ±${pct(r.event_move_pct, 1)}`)
                  .join(' · ') + (events.length > 4 ? ' …' : '')
              : 'no shortlisted name has a jump priced before its near expiry'
          }
          tone={events.length ? 'warn' : 'neutral'}
        />
        <Kpi
          label={h?.available ? `ATM ${h.index} put under the book` : 'Hedge cost'}
          value={put ? pct(put.cost_pct_book, 2) : '—'}
          sub={
            put && h
              ? `${put.lots} lots at ${inr(put.premium, 1)} · ${pct(put.cost_ann_pct_book, 1)} annualised · book β ${num(h.book_beta, 2)}`
              : h?.reason ?? 'needs a scan and a stored NIFTY chain'
          }
          tone="neutral"
        />
      </div>
    </section>
  )
}

import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type Buildup, type OptionDailyRow, type OptionsBoard, type OptionsHedge } from '../lib/api'
import OptionsPanel, { buildupTag } from '../components/OptionsPanel'
import { ErrorBox, Loading } from '../components/States'
import { Kpi } from '../components/Kpi'
import { dateLabel, inr, num, pct, pctile } from '../lib/format'

// OPTIONS SCREEN: every NSE F&O underlying ranked by what its option market says.
//
// The table is the STORED sweep (momentum options, once a session and refreshed
// intraday), not a live call: 224 chains are ~33k quotes and a minute and a half of
// Kite, which is a job, not a page load. Click a row and that one name's chain is
// fetched live beneath it.
//
// Columns chosen for a momentum desk, after Sensibull's screener and Vtrender's OI
// pages: IV and where it sits in the name's own history, the priced move, skew, PCR,
// max pain against spot, the futures build-up, and whether an event is priced.

type SortKey =
  | 'name' | 'spot_chg_pct' | 'near_atm_iv' | 'iv_pctile' | 'near_move_pct' | 'near_rr25'
  | 'near_pcr_oi' | 'pain_vs_spot' | 'fut_oi_chg_pct' | 'fut_basis_ann' | 'event_move_pct' | 'shortlist_rank'

const STEP = 50
const BUILDUPS: Buildup[] = ['long_buildup', 'short_buildup', 'short_covering', 'long_unwinding', 'flat']

function painVsSpot(r: OptionDailyRow): number | null {
  return r.near_max_pain && r.spot ? r.near_max_pain / r.spot - 1 : null
}

function val(r: OptionDailyRow, k: SortKey): number | string | null {
  if (k === 'pain_vs_spot') return painVsSpot(r)
  if (k === 'shortlist_rank') return r.shortlist_rank ?? null
  return r[k] as number | string | null
}

export default function Options() {
  const [b, setB] = useState<OptionsBoard | null>(null)
  const [h, setH] = useState<OptionsHedge | null>(null)
  const [err, setErr] = useState<Error | null>(null)
  const [sort, setSort] = useState<SortKey>('iv_pctile')
  const [desc, setDesc] = useState(true)
  const [bu, setBu] = useState<Buildup | 'all'>('all')
  const [listOnly, setListOnly] = useState(false)
  const [eventOnly, setEventOnly] = useState(false)
  const [q, setQ] = useState('')
  const [shown, setShown] = useState(STEP)
  const [open, setOpen] = useState<string | null>(null)

  useEffect(() => {
    api.optionsBoard().then(setB).catch((e) => setErr(e instanceof Error ? e : new Error(String(e))))
    api.optionsHedge().then(setH).catch(() => setH(null))
  }, [])

  useEffect(() => setShown(STEP), [sort, desc, bu, listOnly, eventOnly, q])

  const rows = useMemo(() => {
    if (!b) return []
    const xs = b.rows.filter(
      (r) =>
        (bu === 'all' || r.buildup === bu) &&
        (!listOnly || (r.shortlist_rank !== null && r.shortlist_rank !== undefined)) &&
        (!eventOnly || r.event_flag) &&
        (!q || r.name.startsWith(q.toUpperCase())),
    )
    const dir = desc ? -1 : 1
    return [...xs].sort((a, c) => {
      const x = val(a, sort)
      const y = val(c, sort)
      if (x === null || x === undefined) return 1
      if (y === null || y === undefined) return -1
      if (typeof x === 'string' || typeof y === 'string') return dir * String(x).localeCompare(String(y))
      return dir * (x - y)
    })
  }, [b, sort, desc, bu, listOnly, eventOnly, q])

  if (err) return <ErrorBox error={{ message: err.message }} onRetry={() => window.location.reload()} />
  if (!b) return <Loading what="the options sweep" />
  if (!b.available || !b.summary) {
    return (
      <div className="opt">
        <section className="panel">
          <div className="panel__head"><h2>Options</h2></div>
          <p className="panel-note">{b.reason ?? 'No options sweep stored yet.'} The screen reads the
            stored sweep; run <code>momentum options</code> after the Kite login and it fills.</p>
        </section>
      </div>
    )
  }
  const s = b.summary
  const th = (k: SortKey, label: string, title?: string) => (
    <th
      className={`opt__th${sort === k ? ' opt__th--on' : ''}`}
      title={title}
      onClick={() => {
        if (sort === k) setDesc((d) => !d)
        else {
          setSort(k)
          setDesc(k !== 'name' && k !== 'shortlist_rank')
        }
      }}
    >
      {label}{sort === k ? (desc ? ' ↓' : ' ↑') : ''}
    </th>
  )
  const put = h?.available ? h.atm_put : null
  const otm = h?.available ? h.otm_put : null

  return (
    <div className="opt">
      <header className="panel__head opt__pagehead">
        <h2>Options</h2>
        <span className="panel__sub">
          {s.names} stocks and {s.indices} indices · stored {dateLabel(b.as_of)}
          {s.intraday ? ' (intraday refresh)' : ' (closing chains)'}
          {s.computed_at ? ` at ${s.computed_at.slice(11, 16)} UTC` : ''} · shortlist of {dateLabel(b.scan_date)}
        </span>
      </header>

      <div className="opt__kpis">
        {b.indices.map((ix) => (
          <Kpi
            key={ix.name}
            label={`${ix.name} · ${dateLabel(ix.near_expiry)} (${ix.near_dte}d)`}
            value={ix.near_move_pct ? `±${(100 * ix.near_move_pct).toFixed(2)}%` : '—'}
            sub={`IV ${ix.near_atm_iv ? (100 * ix.near_atm_iv).toFixed(1) : '—'}% · PCR ${num(ix.near_pcr_oi, 2)} · pain ${inr(ix.near_max_pain, 0)} · ${inr(ix.near_put_wall, 0)}/${inr(ix.near_call_wall, 0)}${ix.next_atm_iv ? ` · ${dateLabel(ix.next_expiry)} IV ${(100 * ix.next_atm_iv).toFixed(1)}%` : ''}`}
          />
        ))}
        <Kpi
          label="Stock IV, median"
          value={s.median_stock_iv ? `${(100 * s.median_stock_iv).toFixed(1)}%` : '—'}
          sub={`${s.with_pctile} of ${s.names} names have 20+ sessions of history for a percentile`}
        />
        <Kpi
          label="Long build-ups"
          value={String(s.buildup_counts.long_buildup)}
          sub={`${s.buildup_counts.short_buildup} short build-up · ${s.buildup_counts.short_covering} short covering · ${s.buildup_counts.long_unwinding} long unwinding · ${s.buildup_counts.flat} flat`}
          tone={s.buildup_counts.long_buildup ? 'good' : 'neutral'}
        />
        <Kpi
          label="Events priced"
          value={String(s.event_flags)}
          sub={`a jump of ≥${pct(b.event_flag_at?.stock ?? 0.02, 0)} explaining a third of the near expiry's variance`}
          tone={s.event_flags ? 'warn' : 'neutral'}
        />
        <Kpi
          label={h?.available ? `Hedge: ${h.index} put under the shortlist` : 'Hedge cost'}
          value={put ? pct(put.cost_pct_book, 2) : '—'}
          sub={
            put && h
              ? `ATM ${inr(put.strike, 0)} × ${put.lots} lots = ${inr(put.cost, 0)} to ${dateLabel(h.expiry)} (${pct(put.cost_ann_pct_book, 1)} p.a.)${otm ? ` · 5% OTM ${inr(otm.strike, 0)}: ${pct(otm.cost_pct_book, 2)}` : ''} · book β ${num(h.book_beta, 2)} on ${inr(h.book_value, 0)}`
              : h?.reason ?? 'needs a scan and a stored NIFTY chain'
          }
        />
      </div>

      <section className="panel">
        <header className="panel__head opt__controls">
          <h2>Every F&amp;O stock</h2>
          <div className="opt__filters">
            <select className="opt__select" value={bu} onChange={(e) => setBu(e.target.value as Buildup | 'all')} aria-label="Build-up">
              <option value="all">Any build-up</option>
              {BUILDUPS.map((k) => (
                <option key={k} value={k}>{b.labels?.[k] ?? k}</option>
              ))}
            </select>
            <button type="button" className={`chip${listOnly ? ' chip--on' : ''}`} onClick={() => setListOnly((v) => !v)}>
              On the shortlist
            </button>
            <button type="button" className={`chip${eventOnly ? ' chip--on' : ''}`} onClick={() => setEventOnly((v) => !v)}>
              Event priced
            </button>
            <input
              className="opt__search"
              placeholder="Symbol…"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              aria-label="Filter by symbol prefix"
            />
          </div>
        </header>
        <div className="table-wrap">
          <table className="arb__table opt__table">
            <thead>
              <tr>
                {th('name', 'Name')}
                {th('shortlist_rank', 'List', 'Rank on the official shortlist')}
                {th('spot_chg_pct', 'Spot Δ')}
                {th('near_atm_iv', 'IV', 'Near-expiry ATM implied vol')}
                {th('iv_pctile', 'IV %ile', "Against the name's stored history, 20+ sessions")}
                {th('near_move_pct', 'Move', 'One-sigma move to the near expiry')}
                {th('near_rr25', 'Skew', '25-delta put IV minus call IV, vol points')}
                {th('near_pcr_oi', 'PCR')}
                {th('pain_vs_spot', 'Pain', 'Max pain strike against spot')}
                <th>Build-up</th>
                {th('fut_oi_chg_pct', 'Fut OI Δ', 'Futures OI change on the session, all expiries')}
                {th('fut_basis_ann', 'Basis', 'Near future basis, annualised')}
                {th('event_move_pct', 'Event', 'Jump move implied by the term structure')}
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, shown).map((r) => {
                const isOpen = open === r.name
                return (
                  <OptionsRow key={r.name} r={r} isOpen={isOpen} onToggle={() => setOpen(isOpen ? null : r.name)} />
                )
              })}
            </tbody>
          </table>
        </div>
        <div className="table-foot">
          {rows.length} names{rows.length > shown ? ` · showing ${shown}` : ''}
          {rows.length > shown && (
            <>
              {' · '}
              <button type="button" className="chip" onClick={() => setShown((n) => n + STEP)}>
                show {Math.min(STEP, rows.length - shown)} more
              </button>
            </>
          )}
          {' · '}click a row for its live chain · IV %ile fills in as sessions accumulate (20 needed)
        </div>
      </section>
    </div>
  )
}

function OptionsRow({ r, isOpen, onToggle }: { r: OptionDailyRow; isOpen: boolean; onToggle: () => void }) {
  const pain = painVsSpot(r)
  const thin = r.near_iv_quality === 'thin'
  return (
    <>
      <tr className={`opt__row${isOpen ? ' opt__row--open' : ''}`} onClick={onToggle}>
        <td>
          {r.isin ? (
            <Link to={`/snapshot/${r.isin}`} onClick={(e) => e.stopPropagation()}>{r.name}</Link>
          ) : (
            r.name
          )}
        </td>
        <td className="num">{r.shortlist_rank !== null && r.shortlist_rank !== undefined ? `#${r.shortlist_rank}` : ''}</td>
        <td className={`num ${(r.spot_chg_pct ?? 0) < 0 ? 'opt__loss' : (r.spot_chg_pct ?? 0) > 0 ? 'opt__gain' : ''}`}>{pct(r.spot_chg_pct, 2, true)}</td>
        <td className={`num${thin ? ' muted' : ''}`} title={thin ? 'thin chain: call and put IV disagree at the money' : undefined}>
          {r.near_atm_iv === null ? '—' : `${(100 * r.near_atm_iv).toFixed(1)}%`}
        </td>
        <td className="num">{r.iv_pctile === null ? <span className="muted">{r.iv_hist_n ?? 0}/20</span> : pctile(r.iv_pctile)}</td>
        <td className="num">{r.near_move_pct === null ? '—' : `±${(100 * r.near_move_pct).toFixed(1)}%`}</td>
        <td className={`num${(r.near_rr25 ?? 0) > 0.03 ? ' opt__warn' : ''}`}>{r.near_rr25 === null ? '—' : `${r.near_rr25 > 0 ? '+' : ''}${(100 * r.near_rr25).toFixed(1)}`}</td>
        <td className="num">{num(r.near_pcr_oi, 2)}</td>
        <td className="num" title={r.near_max_pain ? `max pain ${inr(r.near_max_pain, 0)}` : undefined}>{pct(pain, 1, true)}</td>
        <td>{buildupTag(r.buildup, r.buildup_label)}</td>
        <td className={`num ${(r.fut_oi_chg_pct ?? 0) > 0 ? 'opt__gain' : (r.fut_oi_chg_pct ?? 0) < 0 ? 'opt__loss' : ''}`}>{pct(r.fut_oi_chg_pct, 1, true)}</td>
        <td className="num">{pct(r.fut_basis_ann, 1, true)}</td>
        <td className={`num${r.event_flag ? ' opt__warn' : ' muted'}`} title={r.event_window ? `jump priced ${r.event_window === 'near' ? 'before' : 'after'} ${dateLabel(r.near_expiry)}` : undefined}>
          {r.event_move_pct === null ? '—' : `±${(100 * r.event_move_pct).toFixed(1)}%${r.event_flag ? ' !' : ''}`}
        </td>
      </tr>
      {isOpen && (
        <tr className="opt__detail">
          <td colSpan={13}>
            <OptionsPanel name={r.name} stored={r} compact />
          </td>
        </tr>
      )}
    </>
  )
}

import React, { Suspense, lazy, type CSSProperties, useEffect, useMemo, useRef, useState } from 'react'
import type { Candidate } from '../lib/api'
import { revealStagger, settle } from '../lib/motion'
// Lazy: this is what actually pulled lightweight-charts onto the dashboard.
// ShortlistTable -> ExpandedRow -> PriceChart -> lightweight-charts, so the
// click-a-row-to-chart feature was costing every visitor the whole charting library
// before the shortlist could paint, whether or not they ever expanded a row.
const ExpandedRow = lazy(() => import('./ExpandedRow'))
import SignalCell, { SignalLegend } from './SignalCell'
import Sparkline from './Sparkline'
import { BREACH_LABEL, crore, inr, num, pct, pctile, shares, asArray } from '../lib/format'

// Depth-bar cells (inspiration A/C): the "% book" figure is also a magnitude, and a
// bar reading takes less time than reading three digits when scanning eleven rows.
// The bar is scaled to the largest % book among the CURRENT sort/rows, not to some
// fixed cap, because the cap itself is already shown at the foot of the column via
// the risk footer -- this bar answers "how big is this one relative to the others
// on screen today", a different and complementary question.
type BarStyle = CSSProperties & { '--bar'?: string }

type SortKey =
  | 'rank' | 'symbol' | 'sector' | 'rs_pctile' | 'conviction'
  | 'entry_ref' | 'stop' | 'shares' | 'one_r' | 'pct_book' | 'adv_20'

// Sorting is client-side because the whole shortlist is already in memory -- it is
// tens of rows, not thousands. Re-fetching per sort would add latency for nothing.

// 13 now that the sparkline column exists. ExpandedRow spans this, so it must
// track the header count or the in-row chart stops filling the table width.
const N_COLS = 13

export default function ShortlistTable({ rows }: { rows: Candidate[] }) {
  const [key, setKey] = useState<SortKey>('rank')
  const [asc, setAsc] = useState(true)
  // Which row is expanded. Single-open: two charts side by side in a narrow column
  // are worse than one, and it keeps only one history payload in flight.
  const [openIsin, setOpenIsin] = useState<string | null>(null)

  // The rows arrive in rank order, and the stagger says so before a single symbol has
  // been read. Re-runs when the rows change (a sort, a new scan) because the ORDER is
  // the thing being communicated -- a re-sort that silently swapped rows would lose it.
  const bodyRef = useRef<HTMLTableSectionElement | null>(null)
  useEffect(() => {
    if (!bodyRef.current) return
    const rows = bodyRef.current.querySelectorAll('tr.row')
    revealStagger(rows, { y: 5, stagger: 0.022 })
    return () => settle(rows)
  }, [rows])

  const sorted = useMemo(() => {
    const out = [...rows]
    out.sort((a, b) => {
      const av = a[key] as number | string | null
      const bv = b[key] as number | string | null
      // Nulls always sort last regardless of direction: an unmeasurable value is not
      // "smallest", and letting it float to the top would bury the real leaders.
      if (av === null || av === undefined) return 1
      if (bv === null || bv === undefined) return -1
      const cmp =
        typeof av === 'string' && typeof bv === 'string'
          ? av.localeCompare(bv)
          : Number(av) - Number(bv)
      return asc ? cmp : -cmp
    })
    return out
  }, [rows, key, asc])

  const maxPctBook = Math.max(0.0001, ...rows.map((r) => r.pct_book ?? 0))

  const th = (k: SortKey, label: string, cls = '') => (
    <th
      className={`${cls} th--sortable${key === k ? ' th--active' : ''}`}
      onClick={() => {
        if (key === k) setAsc(!asc)
        else {
          setKey(k)
          // Rank and symbol read naturally ascending; every metric reads best-first.
          setAsc(k === 'rank' || k === 'symbol')
        }
      }}
      role="columnheader"
      aria-sort={key === k ? (asc ? 'ascending' : 'descending') : 'none'}
    >
      {label}
      {key === k && <span className="th__arrow">{asc ? '▲' : '▼'}</span>}
    </th>
  )

  return (
    <div className="table-wrap">
      <table className="shortlist">
        <thead>
          <tr>
            {th('rank', '#', 'num')}
            {th('symbol', 'Symbol')}
            {th('sector', 'Sector')}
            {th('rs_pctile', 'RS', 'num')}
            <th className="th--spark" title="Adjusted close, last 60 sessions. Each row is scaled to its own range, so the shape is comparable but the height is not.">
              60d
            </th>
            <th>Signals</th>
            {th('entry_ref', 'Entry', 'num')}
            {th('stop', 'Stop', 'num')}
            {th('one_r', '1R', 'num')}
            {th('shares', 'Shares', 'num')}
            {th('pct_book', '% book', 'num')}
            {th('conviction', 'Conv', 'num')}
            <th>Status</th>
          </tr>
        </thead>
        <tbody ref={bodyRef}>
          {sorted.map((c) => (
            <React.Fragment key={c.isin}>
            <tr
              className={
                'row' +
                (c.trader_sheet ? ' row--dip' : '') +
                (openIsin === c.isin ? ' row--open' : '')
              }
              onClick={() => setOpenIsin(openIsin === c.isin ? null : c.isin)}
              title={openIsin === c.isin ? 'Collapse chart' : 'Show chart'}
            >
              <td className="num muted">
                <span className={`disc${openIsin === c.isin ? ' disc--open' : ''}`}>▸</span>
                {c.rank}
              </td>
              <td className="sym">
                <span className="sym__name">{c.symbol}</span>
                {/* NEW is the most actionable fact about a row: these triggers fire
                    on events, so 75-100% of the list turns over each session and a
                    carried-over name is one you have already seen and decided on. */}
                {c.is_new === true && (
                  <span
                    className="tag tag--new"
                    title="Not on the previous scan — a fresh trigger today"
                  >
                    NEW
                  </span>
                )}
                {c.is_new === false && c.days_on_list !== null && (
                  <span
                    className="tag tag--carried"
                    title={`On the list for ${c.days_on_list} consecutive scans, first seen ${c.first_seen ?? 'unknown'}${
                      c.rank_change
                        ? `. Moved ${c.rank_change > 0 ? 'up' : 'down'} ${Math.abs(c.rank_change)} place(s).`
                        : ''
                    }`}
                  >
                    d{c.days_on_list}
                  </span>
                )}
                {c.is_sme && <span className="tag tag--sme" title="SME platform">SME</span>}
                {c.trader_sheet && (
                  <span className="tag tag--dip" title="Trader sheet: dip entry">DIP</span>
                )}
              </td>
              <td className="sector">
                {c.sector ?? <span className="muted">unmapped</span>}
                {c.sector_rank !== null && (
                  <span className="sector__rank">#{c.sector_rank}</span>
                )}
              </td>
              <td className="num strong">{pctile(c.rs_pctile)}</td>
              <td className="sparkcell">
                <Sparkline spark={c.spark} />
              </td>
              <td className="sigcol">
                <SignalCell c={c} />
              </td>
              <td className="num">{inr(c.entry_ref, 2)}</td>
              <td className="num loss">{inr(c.stop, 2)}</td>
              <td className="num">{num(c.one_r, 2)}</td>
              <td className="num">{shares(c.shares)}</td>
              <td
                className="num barcell"
                style={{ '--bar': `${((c.pct_book ?? 0) / maxPctBook) * 100}%` } as BarStyle}
              >
                {pct(c.pct_book, 1)}
              </td>
              <td className="num">
                <ConvictionPip score={c.conviction} />
              </td>
              <td className="status">
                {asArray<string>(c.breach_flags, 'breach_flags').length === 0 ? (
                  <span className="pill pill--ok">ok</span>
                ) : (
                  asArray<string>(c.breach_flags, 'breach_flags').map((f) => (
                    <span key={f} className="pill pill--breach" title={f}>
                      {BREACH_LABEL[f] ?? f}
                    </span>
                  ))
                )}
              </td>
            </tr>
            {openIsin === c.isin && (
              <Suspense
                fallback={
                  <tr>
                    <td colSpan={N_COLS} className="muted">
                      loading chart…
                    </td>
                  </tr>
                }
              >
                <ExpandedRow
                  isin={c.isin}
                  colSpan={N_COLS}
                  onClose={() => setOpenIsin(null)}
                />
              </Suspense>
            )}
            </React.Fragment>
          ))}
        </tbody>
      </table>
      <SignalLegend />
      <div className="table-foot">
        Click any row to open its chart in place. Entry is a{' '}
        <strong>next-open reference</strong> — this is an end-of-day scan, so the
        signalling bar has already closed. Largest ADV here is{' '}
        {crore(Math.max(...sorted.map((s) => s.adv_20 ?? 0)))}.
      </div>
    </div>
  )
}

function ConvictionPip({ score }: { score: number | null }) {
  if (score === null) return <span className="muted">—</span>
  const band = score >= 7.5 ? 'high' : score >= 5 ? 'mid' : 'low'
  return <span className={`conv conv--${band}`}>{score.toFixed(1)}</span>
}

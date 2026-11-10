import { useState } from 'react'
import { Link } from 'react-router-dom'
import type { FactorBlock, FactorExposure } from '../lib/api'
import { dateLabel, pctile } from '../lib/format'
import { FactorTrack, FactorTrend, GROUP_TITLES, rawLine, sigma } from './factorUi'

// STYLE FACTOR EXPOSURES on the Snapshot page, after Bloomberg TLTS.
//
// The bar is the stock against the market (0 = cap-weighted average); the tick is
// its peer group's cap-weighted average, so the row answers both "how different from
// the market" and "how different from its own industry". Shared drawing lives in
// factorUi.tsx so the Factors screen and the dashboard read identically.
//
// THREE VIEWS. *Style Summary* and *PORT MAC3* list the factors exactly as TLTS does,
// in the terminal's order, so the page can be held against a Bloomberg screen line by
// line. *All factors* is the full grouped set, including what Bloomberg does not show
// (Volatility and Quality composites inside MAC3, the other idiosyncratic windows).
//
// The thin band under each bar is the three-month range with its median notched:
// TLTS's Exposure History box, folded into the same row.
//
// ONE LINE PER FACTOR. The first version put the raw input on a second line under
// each name, which made nineteen rows of two different heights -- the untidiness was
// the ragged rhythm, not the content. The raw value now sits on the same line,
// muted and right-aligned against the bar.

const GROUPS = ['style', 'fundamental', 'idio'] as const
type View = 'summary' | 'mac3' | 'all'
const VIEW_LABELS: Record<View, string> = { summary: 'Style Summary', mac3: 'PORT MAC3', all: 'All factors' }
const STORAGE_KEY = 'mt.factorView'

// TLTS calls an active exposure "noticeable" from about half a sigma: on 2026-10-22 it
// listed GCSL's −0.70σ Valuation and +0.98σ Residual Volatility, not its +0.23σ Beta.
const NOTICEABLE = 0.5

function initialView(): View {
  try {
    const v = localStorage.getItem(STORAGE_KEY)
    if (v === 'summary' || v === 'mac3' || v === 'all') return v
  } catch {
    /* storage blocked: default */
  }
  return 'mac3'
}

function list(names: string[]): string {
  if (names.length <= 1) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** The two TLTS text summaries: exposure today, and today against three months. */
function summarise(symbol: string, market: string, asOf: string, rows: FactorExposure[]): string[] {
  const out: string[] = []
  const hi = rows.filter((r) => r.exposure !== null && r.exposure >= NOTICEABLE).map((r) => r.label)
  const lo = rows.filter((r) => r.exposure !== null && r.exposure <= -NOTICEABLE).map((r) => r.label)
  const when = dateLabel(asOf)
  if (hi.length) out.push(`${symbol} had noticeably higher exposure to ${list(hi)} than the ${market} as of ${when}.`)
  if (lo.length) out.push(`${hi.length ? 'It also had' : `${symbol} had`} lower exposure to ${list(lo)}.`)
  if (!hi.length && !lo.length) out.push(`${symbol} sat within ±${NOTICEABLE}σ of the ${market} on every factor as of ${when}.`)

  // Against its own recent past: outside the middle half of the three-month range,
  // by at least 0.1σ, so a flat series does not report noise as a move.
  const up: string[] = []
  const down: string[] = []
  for (const r of rows) {
    const g = r.range_3m
    if (!g || r.exposure === null || g.n < 20) continue
    const band = Math.max(0.1, (g.max - g.min) / 4)
    if (r.exposure - g.median >= band) up.push(r.label)
    else if (g.median - r.exposure >= band) down.push(r.label)
  }
  if (up.length || down.length) {
    const a = up.length ? `${list(up)} ${up.length === 1 ? 'was' : 'were'} higher than normal` : ''
    const b = down.length ? `${list(down)} ${down.length === 1 ? 'was' : 'were'} lower` : ''
    out.push(`Against the last three months, ${[a, b].filter(Boolean).join(' while ')}.`)
  }
  return out
}

export default function FactorPanel({ f, symbol }: { f: FactorBlock | null | undefined; symbol: string }) {
  const [picked, setView] = useState<View>(initialView)
  const choose = (v: View) => {
    setView(v)
    try {
      localStorage.setItem(STORAGE_KEY, v)
    } catch {
      /* not remembered; harmless */
    }
  }

  if (!f) {
    return (
      <section className="panel fpanel">
        <div className="panel__head">
          <h2>Factor exposures</h2>
        </div>
        <p className="panel-note">
          Not computed for this name. Exposures cover the scan's gated universe (verified,
          above the ADV and price floors) and are rebuilt after each day's scan.
        </p>
      </section>
    )
  }
  // A Snapshot cached before the views shipped has none: show everything, not nothing.
  const view: View = f.views ? picked : 'all'
  const raw = f.raw ?? {}
  const byKey = new Map(f.factors.map((x) => [x.key, x]))
  const ordered = (keys: string[] | undefined) =>
    (keys ?? []).map((k) => byKey.get(k)).filter((x): x is FactorExposure => !!x)
  const viewRows = view === 'all' ? f.factors : ordered(f.views?.[view])
  const sections: Array<{ title: string | null; rows: FactorExposure[] }> =
    view === 'all'
      ? GROUPS.map((g) => ({ title: GROUP_TITLES[g], rows: f.factors.filter((x) => x.group === g) }))
      : [{ title: null, rows: viewRows }]
  const notes = view === 'all' ? [] : summarise(symbol, f.market, f.as_of, viewRows)

  return (
    <section className="panel fpanel">
      <div className="panel__head">
        <h2>Factor exposures</h2>
        <span className="panel__sub">
          vs the cap-weighted {f.market} universe · peers: {f.peer_group ?? '—'} ({f.peer_count}) ·{' '}
          {dateLabel(f.as_of)} · <Link to="/factors">factor screen</Link>
        </span>
      </div>

      <div className="fview">
        <div className="range" role="tablist" aria-label="Factor view">
          {(Object.keys(VIEW_LABELS) as View[]).map((v) => (
            <button
              key={v}
              role="tab"
              aria-selected={view === v}
              disabled={!f.views && v !== 'all'}
              className={`range__btn${view === v ? ' range__btn--on' : ''}`}
              onClick={() => choose(v)}
            >
              {VIEW_LABELS[v]}
            </button>
          ))}
        </div>
        <div className="flegend" aria-hidden="true">
          <span><span className="flegend__bar" /> this stock</span>
          <span><span className="flegend__tick" /> peer average</span>
          <span><span className="flegend__range" /> 3-month range, median notched</span>
          <span className="muted">guides at ±1σ and ±2σ</span>
        </div>
      </div>

      {notes.length > 0 && (
        <ul className="fsummary">
          {notes.map((n) => <li key={n}>{n}</li>)}
        </ul>
      )}

      <div role="table" aria-label="Factor exposures" className="ftable">
        <div className="frow frow--head" role="row">
          <span role="columnheader">Factor</span>
          <span role="columnheader" className="frow__axis">
            <span>−3σ</span>
            <span>0</span>
            <span>+3σ</span>
          </span>
          <span role="columnheader" className="num">Stock</span>
          <span role="columnheader" className="num">Peers</span>
          <span role="columnheader" className="num" title="Share of peers with a lower exposure">
            Peer %ile
          </span>
          <span role="columnheader" className="num">6 months</span>
        </div>
        {sections.map((sec) => (
          <div key={sec.title ?? view} role="rowgroup">
            {sec.title && (
              <div className="frow frow--group" role="row">
                <span role="cell">{sec.title}</span>
              </div>
            )}
            {sec.rows.map((x) => {
              const line = rawLine(x.key, raw)
              const rv = x.group === 'idio' ? raw[x.key] : null
              const tone = rv == null ? 'ink' : rv >= 0 ? 'gain' : 'loss'
              return (
                <div className="frow" role="row" key={x.key} title={`${x.label}: ${x.definition}`}>
                  <span className="frow__name" role="cell">
                    <span className="frow__label">{x.label}</span>
                    {line && <span className="frow__raw">{line}</span>}
                  </span>
                  <span role="cell">
                    <FactorTrack v={x.exposure} peer={x.peer_mean} tone={tone} range={x.range_3m ?? null} />
                  </span>
                  <span role="cell" className={`frow__value frow__value--${tone}`}>
                    {sigma(x.exposure)}
                  </span>
                  <span role="cell" className="frow__value frow__value--muted">
                    {sigma(x.peer_mean)}
                  </span>
                  <span role="cell" className="frow__value frow__value--muted">
                    {x.peer_pctile === null ? '—' : pctile(x.peer_pctile)}
                  </span>
                  <span role="cell" className="frow__trend">
                    <FactorTrend values={f.history.series[x.key] ?? []} />
                  </span>
                </div>
              )
            })}
          </div>
        ))}
      </div>

      <p className="panel-note">
        Definitions follow Bloomberg TLTS / MAC3 where the data allows. Fundamentals are a
        Screener snapshot{f.fundamentals_as_of ? ` (${dateLabel(f.fundamentals_as_of)})` : ''}, so
        their history starts on 23 Oct 2026; the price factors go back a year. Not available:
        bid-ask spread and forward estimates. Variability is a proxy (how much 3, 5 and 10-year
        growth disagree, and ROE against its 5-year mean), because the feed has no annual
        history. Leverage is blank for lenders. Bloomberg standardises against its own
        universe and "IN Index", so compare ranks and signs, not decimals.
      </p>
    </section>
  )
}

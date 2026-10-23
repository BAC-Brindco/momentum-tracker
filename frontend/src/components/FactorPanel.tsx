import { Link } from 'react-router-dom'
import type { FactorBlock } from '../lib/api'
import { dateLabel, pctile } from '../lib/format'
import { FactorTrack, FactorTrend, GROUP_TITLES, rawLine, sigma } from './factorUi'

// STYLE FACTOR EXPOSURES on the Snapshot page, after Bloomberg TLTS.
//
// The bar is the stock against the market (0 = cap-weighted average); the tick is
// its peer group's cap-weighted average, so the row answers both "how different from
// the market" and "how different from its own industry". Shared drawing lives in
// factorUi.tsx so the Factors screen and the dashboard read identically.
//
// ONE LINE PER FACTOR. The first version put the raw input on a second line under
// each name, which made nineteen rows of two different heights -- the untidiness was
// the ragged rhythm, not the content. The raw value now sits on the same line,
// muted and right-aligned against the bar.

const GROUPS = ['style', 'fundamental', 'idio'] as const

export default function FactorPanel({ f }: { f: FactorBlock | null | undefined }) {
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
  const raw = f.raw ?? {}
  return (
    <section className="panel fpanel">
      <div className="panel__head">
        <h2>Factor exposures</h2>
        <span className="panel__sub">
          vs the cap-weighted {f.market} universe · peers: {f.peer_group ?? '—'} ({f.peer_count}) ·{' '}
          {dateLabel(f.as_of)} · <Link to="/factors">factor screen</Link>
        </span>
      </div>

      <div className="flegend" aria-hidden="true">
        <span><span className="flegend__bar" /> this stock</span>
        <span><span className="flegend__tick" /> peer average</span>
        <span className="muted">guides at ±1σ and ±2σ</span>
      </div>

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
        {GROUPS.map((g) => (
          <div key={g} role="rowgroup">
            <div className="frow frow--group" role="row">
              <span role="cell">{GROUP_TITLES[g]}</span>
            </div>
            {f.factors
              .filter((x) => x.group === g)
              .map((x) => {
                const line = rawLine(x.key, raw)
                const rv = g === 'idio' ? raw[x.key] : null
                const tone = rv == null ? 'ink' : rv >= 0 ? 'gain' : 'loss'
                return (
                  <div className="frow" role="row" key={x.key} title={`${x.label}: ${x.definition}`}>
                    <span className="frow__name" role="cell">
                      <span className="frow__label">{x.label}</span>
                      {line && <span className="frow__raw">{line}</span>}
                    </span>
                    <span role="cell">
                      <FactorTrack v={x.exposure} peer={x.peer_mean} tone={tone} />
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
        their history starts today; the price factors go back a year. Not available here:
        bid-ask spread, forward estimates, earnings variability (Quality uses the F-score).
        Leverage is blank for lenders.
      </p>
    </section>
  )
}

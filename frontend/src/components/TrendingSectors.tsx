import { useEffect, useMemo, useState } from 'react'
import {
  api,
  type TrendHorizon,
  type TrendLevel,
  type TrendingSector,
  type TrendingSectors as Trends,
} from '../lib/api'
import DivergingBars, { signedPct } from './DivergingBars'

// TRENDING SECTORS — the third sector surface, and the only one that can say what a
// sector did today.
//
// It sits ABOVE sectoral liquidity and below the regime strip, which makes the page
// read fast-to-slow: today's move, then the fortnight's money flow, then the names
// whose 126-day RS put them on the list. The three disagree constantly and that is
// the point of showing them together.
//
// WHAT THE NUMBER IS, STATED ON THE PANEL
// The headline per sector is the MEDIAN member's percentage change, equal-weighted
// over the verified and liquid universe. It is not a cap-weighted sector index and
// will not match a published one, because this database has no share count or free
// float to weight by. `basis` from the payload is printed under the header rather
// than buried in a tooltip -- a board that looks like a sector index and is not one
// invites exactly the comparison that has to be pre-empted.
//
// TWO CONTROLS, AND ONLY ONE OF THEM REFETCHES
// Horizon (1D/1W/1M) re-sorts the rows already in hand -- all three horizons ship in
// every response, so it is pure client work.
//
// Granularity does fetch, because the four levels are 276 sector rows with their named
// movers (~120 KB) and the panel opens showing 12 of them. Each level has its own
// cache row on the backend, and fetched levels are kept in a local map, so a level is
// paid for once per page load and re-selecting it is instant.
//
// GRANULARITY IS THE NSE/AMFI FOUR-LEVEL TAXONOMY
//   Broad     12 macro-economic sectors -- the labels the shortlist and the liquidity
//             panel use, so the default view agrees with the rest of the page
//   Sector    22
//   Industry  58   "Realty", "Gas", "Cement & Cement Products"
//   Basic    184   "Leather And Leather Products", "Education", "Copper" -- the
//             granularity a published trending-sectors board shows
//
// The finer the level, the fewer names each median rests on. Rows under
// min_sector_members are marked `thin` and can be hidden, but they are never dropped
// from the payload: at Basic Industry most buckets are thin, and that is a true fact
// about splitting ~1,400 names 184 ways rather than something to hide.

const HORIZON_KEY: Record<TrendHorizon, keyof TrendingSector> = {
  d1: 'median_d1',
  w1: 'median_w1',
  m1: 'median_m1',
}


function medianOf(row: TrendingSector, h: TrendHorizon): number | null {
  return (row[HORIZON_KEY[h]] as number | null) ?? null
}

export default function TrendingSectors() {
  const [level, setLevel] = useState<TrendLevel>('broad')
  // Every level fetched so far. Switching back to one already seen must not re-pay a
  // round trip, and on a cold backend cache that round trip is ~8 seconds.
  const [byLevel, setByLevel] = useState<Partial<Record<TrendLevel, Trends>>>({})
  const [err, setErr] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [horizon, setHorizon] = useState<TrendHorizon>('d1')
  const [hideThin, setHideThin] = useState(false)

  const t = byLevel[level] ?? null

  useEffect(() => {
    if (byLevel[level]) return
    let live = true
    setLoading(true)
    api
      .trendingSectors(level)
      .then((d) => {
        if (live) setByLevel((prev) => ({ ...prev, [level]: d }))
      })
      .catch((e) => {
        if (live) setErr(String(e?.message ?? e))
      })
      .finally(() => {
        if (live) setLoading(false)
      })
    return () => {
      live = false
    }
  }, [level, byLevel])


  const rows = useMemo(() => {
    if (!t) return []
    const base = hideThin ? t.rows.filter((r) => !r.thin) : t.rows
    // Nulls last regardless of direction: a sector with no median for this horizon
    // has not been measured, and floating it to either end would read as a verdict.
    return [...base].sort((a, b) => {
      const av = medianOf(a, horizon)
      const bv = medianOf(b, horizon)
      if (av === null) return 1
      if (bv === null) return -1
      return bv - av
    })
  }, [t, horizon, hideThin])


  if (err) return null // never let this panel break the dashboard
  if (!t) return null // first load; the panel appears when the first level lands

  if (!t.available) {
    return (
      <section className="panel" id="trending">
        <header className="panel__head">
          <h2>Trending sectors</h2>
          <div className="panel__sub">unavailable</div>
        </header>
        <div className="flows__empty">{t.reason ?? 'no sector trend data'}</div>
      </section>
    )
  }

  const hLabel = t.horizons?.find((h) => h.key === horizon)
  const anchor = t.anchors?.[horizon]

  return (
    <section className="panel trend" id="trending">
      <header className="panel__head">
        <h2>Trending sectors</h2>
        <div className="panel__sub">
          {rows.length} of {t.rows.length}{' '}
          <span title={`NSE calls this level "${t.level_nse_name}"`}>
            {(t.level_nse_name ?? '').toLowerCase()}
          </span>{' '}
          buckets, {t.universe_members} gated names
          {t.unmapped_members ? <>, {t.unmapped_members} unclassified, excluded</> : null}
          {loading && <>, loading…</>}
          {anchor && hLabel && (
            <>
              {' '}
            , {hLabel.label} = {hLabel.sessions} session
              {hLabel.sessions === 1 ? '' : 's'}, vs {anchor}
            </>
          )}
        </div>

        <div className="trend__controls">
          <div className="seg" role="group" aria-label="Horizon">
            {(t.horizons ?? []).map((h) => (
              <button
                key={h.key}
                type="button"
                className={`seg__btn${horizon === h.key ? ' seg__btn--on' : ''}`}
                onClick={() => setHorizon(h.key as TrendHorizon)}
                title={`${h.label}: change over the last ${h.sessions} trading session${
                  h.sessions === 1 ? '' : 's'
                }`}
              >
                {h.label}
              </button>
            ))}
          </div>
          <div className="seg" role="group" aria-label="Granularity">
            {(t.levels ?? []).map((l) => (
              <button
                key={l.key}
                type="button"
                className={`seg__btn${level === l.key ? ' seg__btn--on' : ''}`}
                onClick={() => setLevel(l.key)}
                title={
                  `${l.nse_name} — ${l.buckets} buckets in the classification` +
                  (l.key === 'broad'
                    ? '. The labels the shortlist and the liquidity panel also use.'
                    : l.key === 'basic'
                      ? '. The granularity a published trending-sectors board shows.'
                      : '')
                }
              >
                {l.label}
                <span className="seg__count">{l.buckets}</span>
              </button>
            ))}
          </div>

          {/* Only offered where it changes anything. At Broad one sector is thin; at
              Basic Industry most are, and scanning 124 noise rows to find the 41 with
              enough members behind them is the difference between usable and not. */}
          {(t.thin_rows ?? 0) > 0 && (
            <button
              type="button"
              className={`seg__btn seg__btn--solo${hideThin ? ' seg__btn--on' : ''}`}
              onClick={() => setHideThin((v) => !v)}
              title={`${t.thin_rows} bucket(s) hold fewer than ${t.min_sector_members} gated names, so their median is noise rather than a reading. Hidden rows are still in the payload.`}
            >
              {hideThin ? 'showing full only' : `hide ${t.thin_rows} thin`}
            </button>
          )}
        </div>
      </header>

      {/* Printed, not tucked into a tooltip: this board looks like a sector index
          and is not one. */}
      <div className="trend__basis">{t.basis}</div>

      {/* The same diverging treatment as the liquidity panel, because it answers
          the same shape of question: which side of zero, and by how much. The
          advance/decline split and the named movers live in the row title, so the
          panel reads at a glance and rewards a hover. */}
      <DivergingBars
        ariaLabel={`Sector median change over ${hLabel?.label ?? ''}`}
        rows={rows.map((r) => ({
          key: r.sector,
          name: r.sector,
          value: medianOf(r, horizon),
          display: signedPct(medianOf(r, horizon)),
          note: r.thin ? `thin, n=${r.members}` : undefined,
          dim: r.thin,
          title:
            `${r.sector}, ${r.members} members. ` +
            `${r.advances} advancing, ${r.declines} declining. ` +
            (r.top.length
              ? `Best today ${r.top.map((m) => `${m.symbol} ${signedPct(m.chg_pct, 1)}`).join(', ')}.`
              : ''),
        }))}
      />

      <div className="trend__note">
        {t.notes?.vs_sector_rank}
        {level !== 'broad' && t.notes?.granularity ? <> {t.notes.granularity}</> : null}
      </div>
    </section>
  )
}

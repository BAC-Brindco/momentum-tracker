import { Fragment, useEffect, useMemo, useState } from 'react'
import {
  api,
  type TrendHorizon,
  type TrendLevel,
  type TrendingSector,
  type TrendingSectors as Trends,
} from '../lib/api'
import { num } from '../lib/format'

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

const COUNT_KEY: Record<TrendHorizon, keyof TrendingSector> = {
  d1: 'n_d1',
  w1: 'n_w1',
  m1: 'n_m1',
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
  const [open, setOpen] = useState<string | null>(null)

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

  // Collapse any open movers row when the level changes: the sector it belonged to
  // may not exist at the new granularity.
  useEffect(() => setOpen(null), [level])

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

  // Bars are scaled to the widest move IN THE CURRENT VIEW, not to a fixed span. On a
  // quiet day the whole board would otherwise be invisible slivers, and on a violent
  // one every bar would peg. The axis label says what the full width means so the
  // rescaling cannot be mistaken for a bigger move.
  const max = useMemo(
    () => Math.max(0.25, ...rows.map((r) => Math.abs(medianOf(r, horizon) ?? 0))),
    [rows, horizon],
  )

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
          buckets · {t.universe_members} gated names
          {t.unmapped_members ? <> · {t.unmapped_members} unclassified, excluded</> : null}
          {loading && <> · loading…</>}
          {anchor && hLabel && (
            <>
              {' '}
              · {hLabel.label} = {hLabel.sessions} session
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

      <div className="table-wrap">
        <table className="dtable trend__table">
          <thead>
            <tr>
              <th className="num">#</th>
              <th>Sector</th>
              <th className="num" title="Members advancing / declining today. A move under 0.01% counts as unchanged.">
                Adv / Dec (1D)
              </th>
              <th title="Share of members advancing today — is the whole sector moving, or two names and noise?">
                Breadth
              </th>
              <th className="num">
                {hLabel?.label ?? ''} median
              </th>
              <th>
                <span className="trend__axis" title={`Full width = ${num(max, 2)}%, the widest move in this view`}>
                  scaled to ±{num(max, 2)}%
                </span>
              </th>
              <th className="num" title="Members with a bar on both ends of this horizon. Differs per horizon — a recent listing has no 1M change and is excluded rather than counted as flat.">
                n
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => {
              const v = medianOf(r, horizon)
              const n = (r[COUNT_KEY[horizon]] as number) ?? 0
              const pos = (v ?? 0) >= 0
              const w = v === null ? 0 : (Math.abs(v) / max) * 100
              const isOpen = open === r.sector
              const advTotal = r.advances + r.declines + r.unchanged
              return (
                <Fragment key={r.sector}>
                  <tr
                    className={`trend__row${isOpen ? ' trend__row--open' : ''}${
                      r.thin ? ' trend__row--thin' : ''
                    }`}
                    onClick={() => setOpen(isOpen ? null : r.sector)}
                    title={isOpen ? 'Hide movers' : 'Show the biggest movers behind this number'}
                  >
                    <td className="num muted">{i + 1}</td>
                    <td className="trend__name">
                      <span className={`disc${isOpen ? ' disc--open' : ''}`}>▸</span>
                      {r.sector}
                      {r.thin && (
                        <span
                          className="tag tag--thin"
                          title={`Only ${r.members} members — below min_sector_members (${t.min_sector_members}), so this median is noise rather than a reading`}
                        >
                          thin
                        </span>
                      )}
                    </td>
                    <td className="num trend__advdec">
                      <span className="gain">{r.advances}</span>
                      <span className="muted"> / </span>
                      <span className="loss">{r.declines}</span>
                      {r.unchanged > 0 && (
                        <span className="muted" title={`${r.unchanged} unchanged`}>
                          {' '}
                          ({r.unchanged})
                        </span>
                      )}
                    </td>
                    <td>
                      {/* Advance share as a split bar: the adv/dec counts above say
                          how many, this says what fraction, and the fraction is what
                          separates a sector move from two names moving. */}
                      <span className="adbar" title={`${r.advance_pct ?? '—'}% of ${advTotal} members advancing`}>
                        <span
                          className="adbar__adv"
                          style={{ width: `${r.advance_pct ?? 0}%` }}
                        />
                      </span>
                      <span className="adbar__label">
                        {r.advance_pct === null ? '—' : `${num(r.advance_pct, 0)}%`}
                      </span>
                    </td>
                    <td className={`num strong ${v === null ? 'dim' : pos ? 'gain' : 'loss'}`}>
                      {v === null ? '—' : `${pos ? '+' : '−'}${num(Math.abs(v), 2)}%`}
                    </td>
                    <td>
                      {/* Diverging bar from a centre line, so sign is readable
                          without reading the number. */}
                      <span className="divbar">
                        <span className="divbar__axis" />
                        {v !== null && (
                          <span
                            className={`divbar__fill divbar__fill--${pos ? 'pos' : 'neg'}`}
                            style={{ width: `${w / 2}%`, [pos ? 'left' : 'right']: '50%' }}
                          />
                        )}
                      </span>
                    </td>
                    <td className="num muted" title={`${n} of ${r.members} members measurable over this horizon`}>
                      {n}
                    </td>
                  </tr>

                  {isOpen && (
                    <tr className="trend__movers">
                      <td />
                      <td colSpan={6}>
                        {/* Named, so the median can be checked against the names that
                            produced it instead of taken on faith. Always 1D: these
                            are today's movers regardless of the horizon selected,
                            and the header says so. */}
                        <div className="movers">
                          <div className="movers__side">
                            <span className="movers__label">Today's best</span>
                            {r.top.map((m) => (
                              <span key={m.symbol} className="movers__item">
                                {m.symbol}{' '}
                                <span className="gain">+{num(m.chg_pct, 1)}%</span>
                              </span>
                            ))}
                          </div>
                          <div className="movers__side">
                            <span className="movers__label">Today's worst</span>
                            {r.bottom.map((m) => (
                              <span key={m.symbol} className="movers__item">
                                {m.symbol}{' '}
                                <span className={m.chg_pct >= 0 ? 'gain' : 'loss'}>
                                  {m.chg_pct >= 0 ? '+' : '−'}
                                  {num(Math.abs(m.chg_pct), 1)}%
                                </span>
                              </span>
                            ))}
                          </div>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="trend__note">
        {t.notes?.vs_sector_rank}
        {level !== 'broad' && t.notes?.granularity ? <> {t.notes.granularity}</> : null}
      </div>
    </section>
  )
}

import { Fragment, useEffect, useMemo, useState } from 'react'
import { api, type TrendHorizon, type TrendingSector, type TrendingSectors as Trends } from '../lib/api'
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
// TWO CONTROLS, BOTH CLIENT-SIDE
// Horizon (1D/1W/1M) and granularity (broad/detailed) both re-sort and re-render off
// the SAME payload. Neither refetches: the backend returns both granularities and all
// three horizons in one ~8KB response, and a round trip per click would be slower
// than the whole panel.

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
  const [t, setT] = useState<Trends | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [horizon, setHorizon] = useState<TrendHorizon>('d1')
  const [detailed, setDetailed] = useState(false)
  const [open, setOpen] = useState<string | null>(null)

  useEffect(() => {
    api
      .trendingSectors()
      .then(setT)
      .catch((e) => setErr(String(e?.message ?? e)))
  }, [])

  const rows = useMemo(() => {
    if (!t) return []
    const base = detailed ? t.detailed : t.broad
    // Nulls last regardless of direction: a sector with no median for this horizon
    // has not been measured, and floating it to either end would read as a verdict.
    return [...base].sort((a, b) => {
      const av = medianOf(a, horizon)
      const bv = medianOf(b, horizon)
      if (av === null) return 1
      if (bv === null) return -1
      return bv - av
    })
  }, [t, horizon, detailed])

  // Bars are scaled to the widest move IN THE CURRENT VIEW, not to a fixed span. On a
  // quiet day the whole board would otherwise be invisible slivers, and on a violent
  // one every bar would peg. The axis label says what the full width means so the
  // rescaling cannot be mistaken for a bigger move.
  const max = useMemo(
    () => Math.max(0.25, ...rows.map((r) => Math.abs(medianOf(r, horizon) ?? 0))),
    [rows, horizon],
  )

  if (err) return null // never let this panel break the dashboard
  if (!t) return null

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
          {rows.length} {detailed ? 'level-2 sectors' : 'broad sectors'} ·{' '}
          {t.universe_members} gated names
          {t.unmapped_members ? <> · {t.unmapped_members} unclassified, excluded</> : null}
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
            <button
              type="button"
              className={`seg__btn${!detailed ? ' seg__btn--on' : ''}`}
              onClick={() => setDetailed(false)}
              title="The 12 broad sectors — the same labels the shortlist and the liquidity panel use"
            >
              Broad
            </button>
            <button
              type="button"
              className={`seg__btn${detailed ? ' seg__btn--on' : ''}`}
              onClick={() => setDetailed(true)}
              title="The 22 level-2 sectors, for when the broad bucket is too coarse to act on"
            >
              Detailed
            </button>
          </div>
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

      <div className="trend__note">{t.notes?.vs_sector_rank}</div>
    </section>
  )
}

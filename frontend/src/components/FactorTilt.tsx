import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type FactorTilt as Tilt } from '../lib/api'
import { dateLabel } from '../lib/format'
import { FactorTrack, FactorTrend, GROUP_TITLES, sigma } from './factorUi'

// WHAT THE SHORTLIST IS QUIETLY LONG.
//
// The equal-weighted average exposure of today's official shortlist to each style
// factor, against the market at 0. A momentum list is supposed to load on Momentum;
// what this panel exists to show is everything ELSE it loads on without saying so --
// on 2026-10-22 the ten names averaged −2.5σ Size, i.e. a small-cap book, which no
// column of the shortlist states.
//
// Idiosyncratic returns are left out: an average of stock-specific moves across ten
// names is close to noise, and the Snapshot page shows them per name.

export default function FactorTilt() {
  const [t, setT] = useState<Tilt | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    api
      .factorTilt()
      .then(setT)
      .catch(() => setFailed(true))
  }, [])

  if (failed || (t && !t.available)) return null
  if (!t || !t.today) return null

  return (
    <section className="panel ftilt" id="factors">
      <header className="panel__head">
        <h2>Shortlist factor tilt</h2>
        <div className="panel__sub">
          Average exposure of the {t.names} shortlisted names vs the market (0σ),{' '}
          {dateLabel(t.as_of)} · <Link to="/factors">factor screen</Link> ·{' '}
          <Link to="/factors?f=lt_reversal">long-term reversal</Link>
        </div>
      </header>
      <div className="ftilt__grid">
        {(['style', 'fundamental'] as const).map((g) => (
          <div key={g} role="table" aria-label={`Shortlist tilt: ${GROUP_TITLES[g]}`}>
            <div className="frow--group ftilt__head" role="row">
              <span role="cell">{GROUP_TITLES[g]}</span>
            </div>
            {t.factors
              .filter((f) => f.group === g)
              .map((f) => {
                const v = t.today?.[f.key] ?? null
                return (
                  <Link
                    key={f.key}
                    to={`/factors?f=${f.key}`}
                    className="ftilt__row"
                    role="row"
                    title={`${f.label}: ${f.definition}. Click to rank the universe by it.`}
                  >
                    <span className="ftilt__name" role="cell">{f.label}</span>
                    <span role="cell"><FactorTrack v={v} /></span>
                    <span role="cell" className="frow__value">{sigma(v)}</span>
                    <span role="cell" className="frow__trend">
                      <FactorTrend values={t.history.series[f.key] ?? []} width={72} />
                    </span>
                  </Link>
                )
              })}
          </div>
        ))}
      </div>
      <p className="panel-note">
        Equal-weighted over the official list each session. The line covers{' '}
        {t.history.dates.length === 1 ? 'one session' : `${t.history.dates.length} sessions`} with
        a scan, on the same ±3σ axis.
      </p>
    </section>
  )
}

import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError, type History, type Snapshot } from '../lib/api'
import PriceChart from './PriceChart'
import LevelsTable from './LevelsTable'
import MetricsPanel from './MetricsPanel'
import { ErrorBox, Loading } from './States'
import { inr, pct } from '../lib/format'

// The chart now opens INSIDE the shortlist rather than on its own page.
//
// Why: comparing two candidates used to mean navigating away, reading, going back,
// and losing the table's scroll position and sort. Expanding in place keeps the list
// on screen, so the chart is read in the context of the row above it.
//
// /snapshot/:isin still exists and still works -- it is the shareable deep link, and
// the same two components render there. This is an additional way in, not a
// replacement, so a bookmarked URL does not break.
//
// Data is fetched on FIRST EXPAND, not with the shortlist. Eleven candidates would
// otherwise mean eleven history payloads (~250 bars plus eight indicator series
// each) fetched to render a table nobody has clicked yet.

const RANGES = [
  { label: '6M', months: 6 },
  { label: '1Y', months: 12 },
  { label: '2Y', months: 24 },
] as const

function fromDate(months: number): string {
  const d = new Date()
  d.setMonth(d.getMonth() - months)
  return d.toISOString().slice(0, 10)
}

export default function ExpandedRow({
  isin,
  colSpan,
  onClose,
}: {
  isin: string
  colSpan: number
  onClose: () => void
}) {
  const [snap, setSnap] = useState<Snapshot | null>(null)
  const [hist, setHist] = useState<History | null>(null)
  const [months, setMonths] = useState(12)
  const [err, setErr] = useState<{ status?: number; message: string } | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let alive = true
    setLoading(true)
    setErr(null)
    Promise.all([api.snapshot(isin), api.history(isin, fromDate(months))])
      .then(([s, h]) => {
        if (!alive) return
        setSnap(s)
        setHist(h)
      })
      .catch((e) => {
        if (!alive) return
        const ae = e as ApiError
        setErr({ status: ae.status, message: ae.message ?? String(e) })
      })
      .finally(() => alive && setLoading(false))
    // `alive` guards a fast collapse-then-expand of a different row resolving out
    // of order and painting the wrong security's chart.
    return () => {
      alive = false
    }
  }, [isin, months])

  return (
    <tr className="xrow">
      <td colSpan={colSpan} className="xrow__cell">
        <div className="xrow__inner">
          <header className="xrow__head">
            <div>
              <span className="xrow__sym">{snap?.symbol ?? isin}</span>
              {snap && (
                <>
                  <span className="xrow__price">{inr(snap.close, 2)}</span>
                  <span className="xrow__dist">
                    {pct(snap.dist_52w_high, 2, true)} vs 52w high
                  </span>
                </>
              )}
            </div>
            <div className="xrow__actions">
              <div className="range">
                {RANGES.map((r) => (
                  <button
                    key={r.label}
                    className={`range__btn${months === r.months ? ' range__btn--on' : ''}`}
                    onClick={() => setMonths(r.months)}
                  >
                    {r.label}
                  </button>
                ))}
              </div>
              <Link className="btn btn--ghost" to={`/snapshot/${isin}`} title="Open as a full page (shareable link)">
                Full page
              </Link>
              <button className="btn btn--ghost" onClick={onClose} title="Collapse">
                Close
              </button>
            </div>
          </header>

          {loading && <Loading what={snap?.symbol ?? isin} />}
          {err && <ErrorBox error={err} />}
          {!loading && !err && snap && hist && (
            <div className="xrow__body">
              <div className="xrow__chart">
                <PriceChart data={hist} height={520} />
                <div className="chart-note">
                  Corporate-action-adjusted prices ({hist.meta.timezone}). Circles mark
                  corporate actions — the adjusted series shows no jump at those dates
                  by design.
                </div>
                <LevelsTable levels={hist.levels} />
              </div>
              <MetricsPanel s={snap} />
            </div>
          )}
        </div>
      </td>
    </tr>
  )
}

import { useCallback, useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, ApiError, type History, type Snapshot as Snap } from '../lib/api'
import PriceChart from '../components/PriceChart'
import MetricsPanel from '../components/MetricsPanel'
import FactorPanel from '../components/FactorPanel'
import NewsPanel from '../components/NewsPanel'
import { ErrorBox, Loading } from '../components/States'
import { dateLabel, inr, pct } from '../lib/format'

const RANGES = [
  { label: '6M', months: 6 },
  { label: '1Y', months: 12 },
  { label: '2Y', months: 24 },
  { label: '5Y', months: 60 },
] as const

function fromDate(months: number): string {
  const d = new Date()
  d.setMonth(d.getMonth() - months)
  return d.toISOString().slice(0, 10)
}

export default function SnapshotRoute() {
  const { isin = '' } = useParams()
  const [snap, setSnap] = useState<Snap | null>(null)
  const [hist, setHist] = useState<History | null>(null)
  const [months, setMonths] = useState<number>(12)
  const [err, setErr] = useState<{ status?: number; message: string } | null>(null)
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    setLoading(true)
    setErr(null)
    try {
      const [s, h] = await Promise.all([
        api.snapshot(isin),
        api.history(isin, fromDate(months)),
      ])
      setSnap(s)
      setHist(h)
    } catch (e) {
      const ae = e as ApiError
      setErr({ status: ae.status, message: ae.message ?? String(e) })
    } finally {
      setLoading(false)
    }
  }, [isin, months])

  useEffect(() => {
    void load()
  }, [load])

  if (loading) return <Loading what={`snapshot for ${isin}`} />
  if (err) return <ErrorBox error={err} onRetry={() => void load()} />
  if (!snap || !hist) return <ErrorBox error={{ message: 'no data returned' }} onRetry={load} />

  return (
    <>

      <header className="snap-head">
        <div className="snap-head__left">
          <Link to="/" className="crumb">
            ← Shortlist
          </Link>
          <h2 className="snap-head__title">
            {snap.symbol}
            {snap.rank !== null && <span className="snap-head__rank">rank #{snap.rank}</span>}
            {snap.trader_sheet && <span className="tag tag--dip">DIP</span>}
            {!snap.in_scan && (
              <span className="tag tag--context" title="Not a candidate in the latest scan">
                not in scan
              </span>
            )}
          </h2>
          <div className="snap-head__sub">
            {snap.name ?? snap.isin}, {snap.isin}, {snap.sector ?? 'sector unmapped'} ,
            as of {dateLabel(snap.as_of)}
          </div>
        </div>
        <div className="snap-head__right">
          <div className="snap-head__price">{inr(snap.close, 2)}</div>
          <div className="snap-head__dist">
            {pct(snap.dist_52w_high, 2, true)} vs 52w high
          </div>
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
        </div>
      </header>

      <div className="snap-body">
        <div className="snap-body__chart">
          <PriceChart data={hist} />
          <div className="chart-note">
            Corporate-action-adjusted prices ({hist.meta.timezone}). Circles mark
            corporate actions — the adjusted series shows no jump at these dates by
            design, so the marks put the event back on the chart.
          </div>
        </div>
        <NewsPanel isin={snap.isin} hist={hist} />
        <MetricsPanel s={snap} />
        <FactorPanel f={snap.factors} symbol={snap.symbol} />
      </div>
    </>
  )
}

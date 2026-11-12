import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { api, ApiError, type Regime, type ScanResponse } from '../lib/api'
import RegimeStrip from '../components/RegimeStrip'
import SectorFlows from '../components/SectorFlows'
import TrendingSectors from '../components/TrendingSectors'
import RecentRepeats from '../components/RecentRepeats'
import ShortlistTable from '../components/ShortlistTable'
import LivePanel from '../components/LivePanel'
import LiveShortlist from '../components/LiveShortlist'
// Below the fold and fetched on their own: split out of the entry chunk so it stays
// inside its 100 KB budget (test_ui_system). Each renders nothing until loaded.
const FactorTilt = lazy(() => import('../components/FactorTilt'))
const NewsBoard = lazy(() => import('../components/NewsBoard'))
const OptionsStrip = lazy(() => import('../components/OptionsStrip'))
const SentimentPanel = lazy(() => import('../components/SentimentPanel'))
import { DashboardSkeleton, EmptyScan, ErrorBox, NoCandidates } from '../components/States'
import { Kpi } from '../components/Kpi'
import { IconHeat, IconList, IconSectors } from '../components/Icons'
import { dateLabel, num, pctRaw } from '../lib/format'

export default function Dashboard() {
  const [regime, setRegime] = useState<Regime | null>(null)
  const [scan, setScan] = useState<ScanResponse | null>(null)
  const [err, setErr] = useState<{ status?: number; message: string } | null>(null)
  const [loading, setLoading] = useState(true)
  const location = useLocation()

  const load = useCallback(async () => {
    setLoading(true)
    setErr(null)
    try {
      // Both in parallel: they read the same scan_run row, so serialising them would
      // double the wait for no benefit.
      const [r, s] = await Promise.all([api.regime(), api.scan(200)])
      setRegime(r)
      setScan(s)
    } catch (e) {
      const ae = e as ApiError
      setErr({ status: ae.status, message: ae.message ?? String(e) })
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  // The dashboard arrives as a stack of panels, so it arrives as one: regime strip,
  // then trending, then flows, then the shortlist. The order of the stagger IS the
  // reading order, which is the argument the page is making.
  const pageRef = useRef<HTMLDivElement | null>(null)

  // Sidebar links to "Sectoral liquidity" and "Shortlist" are anchors into this same
  // page (they are sections, not routes). A plain <a href="/#flows"> would work but
  // forces a full reload when arriving from another route; scrolling here instead
  // keeps it an SPA navigation. Waits for content to actually be on the page.
  useEffect(() => {
    if (loading || err || !location.hash) return
    const id = location.hash.slice(1)
    const el = document.getElementById(id)
    el?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [location.hash, loading, err, scan])

  // Counted from the rows the API already marked, rather than a second request.
  // null when no prior scan exists -- "0 new" and "cannot tell" are different.
  const newCount =
    scan && scan.candidates.some((c) => c.is_new !== null)
      ? scan.candidates.filter((c) => c.is_new === true).length
      : null

  if (loading) return <DashboardSkeleton />
  if (err) return <ErrorBox error={err} onRetry={() => void load()} />
  if (!regime || !scan) return <ErrorBox error={{ message: 'no data returned' }} onRetry={load} />

  if (!scan.scan_available) {
    return (
      <>
        <RegimeStrip r={regime} />
        <EmptyScan hint={scan.hint} />
      </>
    )
  }

  return (
    <div ref={pageRef} className="page">

      {/* Top-down, and now also fast-to-slow: the market call, then what sectors did
          TODAY, then where money went over the FORTNIGHT, then the names selected on a
          126-day lookback. Each frames the one below it -- the regime sets the size
          multiplier the shortlist uses, and the two sector panels are independent
          checks on the shortlist's sector column, one from price and one from flow.
          They disagree often, and the disagreement is the information. */}
      <RegimeStrip r={regime} />

      {/* Intraday first after the market call: during the session it is the part of
          the page that changes. The official shortlist below is still the decision
          list; this is what tonight's scan would say at the current price. */}
      <LiveShortlist />

      <TrendingSectors />

      <SectorFlows sectors={scan.candidates.map((c) => c.sector).filter(Boolean) as string[]} />

      {scan.stale && (
        <div className="banner banner--warn">
          The pipeline has a newer session than this scan ({dateLabel(scan.as_of)}).
          Prices have moved since these candidates were computed — run{' '}
          <code>momentum recompute-scan</code>.
        </div>
      )}

      {scan.notes && <div className="banner banner--info">{scan.notes}</div>}

      <RecentRepeats />

      <section className="panel" id="shortlist">
        <header className="panel__head">
          <h2>Momentum shortlist</h2>
          <LivePanel />
          <div className="panel__sub">
            {scan.counts && (
              <>
                {scan.counts.universe_rows} passed the gate,{' '}
                {scan.counts.gated_rows} with full history,{' '}
                {scan.counts.strong_rs_rows} cleared the RS cut,{' '}
                <strong>{scan.counts.candidate_rows} fired a timing trigger</strong>
                {newCount !== null && (
                  <>
                   ,{' '}
                    <span className="panel__new" title="Not on the previous scan">
                      {newCount} new today
                    </span>
                  </>
                )}
              </>
            )}
          </div>
        </header>

        {scan.candidates.length === 0 ? (
          <NoCandidates counts={scan.counts ?? undefined} />
        ) : (
          <ShortlistTable rows={scan.candidates} />
        )}
      </section>

      {scan.risk && (
        <section
          className={`kpi-row kpi-row--foot${scan.risk.heat_breaches_cap ? ' kpi-row--breach' : ''}`}
          aria-label="Risk footer"
        >
          <Kpi
            tone={scan.risk.heat_breaches_cap ? 'bad' : 'neutral'}
            icon={<IconHeat />}
            label="Prospective heat"
            value={`${num(scan.risk.prospective_heat_pct, 2)}%`}
            sub={`${pctRaw(scan.risk.heat_cap_pct, 1)} cap`}
          />
          <Kpi
            icon={<IconList />}
            label="Candidates"
            value={String(scan.risk.candidate_count)}
          />
          <Kpi
            icon={<IconSectors />}
            label="Largest sector"
            value={scan.risk.max_sector ?? '—'}
            sub={`${num(scan.risk.max_sector_pct_book, 1)}% / ${pctRaw(scan.risk.sector_cap_pct, 0)} cap`}
          />
        </section>
      )}
      {scan.risk && <div className="risk-foot__note">{scan.risk.note}</div>}

      {/* What the list is long besides momentum: size, beta, value. Directly under
          the shortlist and its risk footer because it describes that list. */}
      <Suspense fallback={null}>
        <FactorTilt />
      </Suspense>

      {/* What the option market prices on the list: the index's move, how the
          shortlist's futures OI is being built, events priced, the cost of a put. */}
      <Suspense fallback={null}>
        <OptionsStrip />
      </Suspense>

      {/* How crowded the mood is: index PCR and skew, VIX percentile, stock build-up
          breadth, stock IV percentile, events priced, news tone. Bands, not a score. */}
      <Suspense fallback={null}>
        <SentimentPanel />
      </Suspense>

      {/* Who on the list is being written about. Live (hourly feed), not cached. */}
      <Suspense fallback={null}>
        <NewsBoard />
      </Suspense>
    </div>
  )
}

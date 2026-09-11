import { Suspense, lazy, useEffect, useState } from 'react'
import { Link, Route, Routes, useLocation } from 'react-router-dom'
import { api, type Health } from './lib/api'
import Dashboard from './routes/Dashboard'
import { Loading } from './components/States'

// CODE SPLITTING: the dashboard must not download the charting library.
//
// lightweight-charts is ~3 MB on disk and the single largest thing in the bundle. It
// reaches the page by three routes, and all three are behind a click:
//   PriceChart          the /snapshot page
//   SectorFlowChart     the sectoral-liquidity drill-down
//   ExpandedRow         click-a-shortlist-row-to-chart -- this is the one that made it
//                       unavoidable, because ShortlistTable is on the landing page
// None of them is on the path a colleague opening the dashboard actually walks, yet
// every one of them was downloading and parsing it before the shortlist could render.
//
// Sparkline is deliberately NOT in that list -- it is hand-rolled SVG precisely so the
// shortlist's 16 little charts cost nothing. See its own comment.
//
// Dashboard stays statically imported: it is the landing route, so lazying it would
// add a round trip to the common case to save nothing.
const SnapshotRoute = lazy(() => import('./routes/Snapshot'))
const Docs = lazy(() => import('./routes/Docs'))
const History = lazy(() => import('./routes/History'))
import { IconDashboard, IconExternal, IconGuide, IconHealth, IconSectors, IconList, IconPulse } from './components/Icons'

// Left icon+label sidebar (inspiration B) replaces the old top bar. It is a shell,
// not a router: "Sectoral liquidity" and "Shortlist" are sections of the same
// Dashboard route, not separate pages, so those two links point at in-page anchors.
// Dashboard.tsx watches location.hash and scrolls to the target itself -- see the
// comment there for why that beats a plain <a href> reload.

export default function App() {
  const { pathname } = useLocation()
  const onDashboard = pathname === '/'

  // The running build, printed in the footer. This exists because of a specific
  // failure: a deploy went out, one person saw it and everyone else kept serving a
  // cached index.html naming the previous bundle, with no error anywhere to suggest
  // they were looking at different builds. The cache headers now prevent that (see
  // app/main.py), but a version anyone can read out loud is what makes the next
  // occurrence a ten-second conversation instead of an afternoon.
  const [health, setHealth] = useState<Health | null>(null)
  useEffect(() => {
    api
      .health()
      .then(setHealth)
      .catch(() => setHealth(null))
  }, [])
  const build = health?.build?.commit

  return (
    <div className="app">
      <aside className="sidebar">
        <Link to="/" className="sidebar__brand">
          <span className="sidebar__brandmark" aria-hidden />
          <span className="sidebar__brandtext">
            Momentum Tracker
            <span className="sidebar__brandsub">NSE · CA-adjusted</span>
          </span>
        </Link>

        <nav className="sidebar__nav" aria-label="Primary">
          <Link to="/" className={`sidebar__link${onDashboard ? ' sidebar__link--active' : ''}`}>
            <IconDashboard className="sidebar__icon" />
            <span className="sidebar__label">Dashboard</span>
          </Link>
          <Link to="/#trending" className="sidebar__link">
            <IconSectors className="sidebar__icon" />
            <span className="sidebar__label">Trending sectors</span>
          </Link>
          <Link to="/#flows" className="sidebar__link">
            <IconSectors className="sidebar__icon" />
            <span className="sidebar__label">Sectoral liquidity</span>
          </Link>
          <Link to="/#shortlist" className="sidebar__link">
            <IconList className="sidebar__icon" />
            <span className="sidebar__label">Shortlist</span>
          </Link>
          <Link
            to="/history"
            className={`sidebar__link${pathname === '/history' ? ' sidebar__link--active' : ''}`}
          >
            <IconPulse className="sidebar__icon" />
            <span className="sidebar__label">Last 2 weeks</span>
          </Link>
          <Link
            to="/guide"
            className={`sidebar__link${pathname === '/guide' ? ' sidebar__link--active' : ''}`}
          >
            <IconGuide className="sidebar__icon" />
            <span className="sidebar__label">Guide</span>
          </Link>
        </nav>

        <div className="sidebar__foot">
          <a href="/api/health" target="_blank" rel="noreferrer" className="sidebar__util">
            <IconHealth className="sidebar__icon" />
            <span className="sidebar__label">Health</span>
            <IconExternal className="sidebar__ext" />
          </a>
          <a href="/docs" target="_blank" rel="noreferrer" className="sidebar__util">
            <span className="sidebar__icon sidebar__icon--text">{'{ }'}</span>
            <span className="sidebar__label">API</span>
            <IconExternal className="sidebar__ext" />
          </a>
        </div>
      </aside>

      <div className="content">
        <main className="main">
          <Suspense fallback={<Loading what="the page" />}>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/snapshot/:isin" element={<SnapshotRoute />} />
            <Route path="/history" element={<History />} />
            <Route path="/guide" element={<Docs />} />
            <Route
              path="*"
              element={
                <div className="state state--empty">
                  <div className="state__title">Not found</div>
                  <Link className="btn" to="/">
                    Back to dashboard
                  </Link>
                </div>
              }
            />
          </Routes>
          </Suspense>
        </main>

        <footer className="footer">
          <div className="footer__row">
            <span>
              Verified securities only · read-only on the nse-eod pipeline · entries are
              next-open references
            </span>
            {build && (
              <span
                className="footer__build"
                title={
                  `Running commit ${health?.build?.commit_full ?? build}` +
                  (health?.build?.branch ? ` on ${health.build.branch}` : '') +
                  '. If a colleague sees a different value on the same URL, one of you ' +
                  'is on a cached build — a hard reload fixes it.'
                }
              >
                build {build}
              </span>
            )}
          </div>
          {/*
            Apache-2.0 attribution for TradingView Lightweight Charts. The text below is
            taken verbatim from the licence header shipped in the distributed bundle
            (dist/lightweight-charts.production.mjs); the npm package contains no separate
            NOTICE file. Required by the licence and TradingView's terms whenever the
            library is used, so it is rendered on every page rather than hidden away.
          */}
          <div className="footer__attr">
            Charts by{' '}
            <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">
              TradingView
            </a>{' '}
            — TradingView Lightweight Charts™, Copyright (c) 2026 TradingView, Inc.
            Licensed under the{' '}
            <a
              href="https://www.apache.org/licenses/LICENSE-2.0"
              target="_blank"
              rel="noreferrer"
            >
              Apache License 2.0
            </a>
            .
          </div>
        </footer>
      </div>
    </div>
  )
}

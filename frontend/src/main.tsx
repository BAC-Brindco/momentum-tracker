import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import App from './App'
import { applyTheme, initialTheme } from './lib/theme'

// Applied BEFORE React mounts. Doing it in a component would paint one frame of the
// default theme first -- the white flash on a dark-theme load that makes an app feel
// cheap, and which no amount of animation afterwards undoes.
applyTheme(initialTheme())
import ErrorBoundary from './components/ErrorBoundary'
import './index.css'

// BrowserRouter (not HashRouter) because FastAPI serves index.html for any unmatched
// non-/api path, so /snapshot/<isin> resolves on a hard refresh too.
ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {/* OUTSIDE BrowserRouter on purpose. A crash inside routing would otherwise
        escape a boundary placed within it, and this must catch everything -- the
        failure it exists for produced an entirely black page with no text at all. */}
    <ErrorBoundary label="app root">
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </ErrorBoundary>
  </React.StrictMode>,
)

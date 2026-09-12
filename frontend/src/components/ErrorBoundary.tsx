import { Component, type ErrorInfo, type ReactNode } from 'react'

/**
 * Catches a render-time crash and SHOWS it, instead of a blank page.
 *
 * WHY THIS EXISTS
 * ---------------
 * React unmounts the whole tree when a render throws and nothing catches it. On a
 * dark theme the result is an entirely black page with no text, no error, and a
 * console message only someone who thinks to open devtools will ever see. That is
 * how this app presented after a successful login on Render: the API was returning
 * 200 with complete payloads on every endpoint, so the only evidence of a fault was
 * the absence of pixels.
 *
 * A tool three people rely on daily must not be able to fail invisibly. This turns an
 * unhandled crash into a legible message with the component stack, so the next
 * failure diagnoses itself instead of costing a round trip.
 *
 * DELIBERATELY NOT A RETRY BUTTON ALONE
 * -------------------------------------
 * "Something went wrong, try again" is barely better than the blank page: retrying a
 * deterministic render error reproduces it. The error text and the component stack
 * are what actually shortens the next debugging session, so they are shown by
 * default rather than hidden behind a toggle.
 */

interface Props {
  children: ReactNode
  /** Where this boundary sits, e.g. "dashboard". Shown so a nested crash is locatable. */
  label?: string
}

interface State {
  error: Error | null
  info: ErrorInfo | null
}

export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, info: null }

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    this.setState({ info })
    // Keep the console record too: the on-screen text is for whoever is looking, the
    // console entry is for whoever asks them to paste it.
    console.error('[ErrorBoundary]', this.props.label ?? 'root', error, info.componentStack)
  }

  render() {
    const { error, info } = this.state
    if (!error) return this.props.children

    return (
      <div
        style={{
          margin: '32px auto',
          maxWidth: 860,
          padding: 24,
          background: 'var(--card, #12161F)',
          border: '1px solid var(--bad, #FF6259)',
          borderRadius: 12,
          color: 'var(--ink, #E7EBF2)',
          fontFamily: "'Montserrat', system-ui, sans-serif",
          fontSize: 13,
          lineHeight: 1.6,
        }}
      >
        <h1 style={{ margin: '0 0 4px', fontSize: 20, color: 'var(--bad, #FF6259)' }}>
          The page failed to render
        </h1>
        <p style={{ margin: '0 0 18px', color: 'var(--faint, #78839A)', fontSize: 11 }}>
          {this.props.label ? `in: ${this.props.label} · ` : ''}
          The data may be fine — this is a display fault. Details below are what to
          report.
        </p>

        <div
          style={{
            padding: '10px 12px',
            marginBottom: 14,
            background: 'rgba(255,98,89,.10)',
            border: '1px solid rgba(255,98,89,.35)',
            borderRadius: 7,
            fontFamily: 'ui-monospace, Consolas, monospace',
            fontSize: 12,
            wordBreak: 'break-word',
          }}
        >
          <strong>{error.name}</strong>: {error.message}
        </div>

        {info?.componentStack && (
          <details open>
            <summary
              style={{
                cursor: 'pointer',
                fontSize: 11,
                textTransform: 'uppercase',
                letterSpacing: '.06em',
                color: 'var(--faint, #78839A)',
                marginBottom: 8,
              }}
            >
              Component stack
            </summary>
            <pre
              style={{
                margin: 0,
                padding: '10px 12px',
                overflowX: 'auto',
                background: 'var(--surface-2)',
                border: '1px solid var(--rule, #242B38)',
                borderRadius: 7,
                fontSize: 11,
                lineHeight: 1.5,
              }}
            >
              {info.componentStack.trim()}
            </pre>
          </details>
        )}

        <div style={{ marginTop: 18, display: 'flex', gap: 10 }}>
          <button
            onClick={() => window.location.reload()}
            style={{
              padding: '9px 14px',
              border: 0,
              borderRadius: 7,
              background: 'var(--accent, #5B8DFF)',
              color: 'var(--ink-on-accent)',
              font: 'inherit',
              fontWeight: 700,
              cursor: 'pointer',
            }}
          >
            Reload
          </button>
          <a
            href="/api/health"
            target="_blank"
            rel="noreferrer"
            style={{
              padding: '9px 14px',
              borderRadius: 7,
              border: '1px solid var(--rule, #242B38)',
              color: 'var(--ink, #E7EBF2)',
              textDecoration: 'none',
            }}
          >
            Check /api/health
          </a>
        </div>
      </div>
    )
  }
}

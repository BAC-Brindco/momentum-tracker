import { useState } from 'react'
import { api } from '../lib/api'
import { useLiveStatus } from '../lib/live'

// Kite connection state, and the one-a-day login when there is no token.
//
// Zerodha has no refresh flow: every morning someone logs in, and the redirect URL
// carries a single-use request_token. If the Strategy_3 harness already did that
// today, the tracker reads its token and this shows "connected". Otherwise the login
// is done here: open Kite, log in, paste the URL you land on.
export default function LivePanel({ compact = false }: { compact?: boolean }) {
  const [st, refresh] = useLiveStatus()
  const [open, setOpen] = useState(false)
  const [val, setVal] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  if (!st) return null
  if (!st.configured) {
    return compact ? null : (
      <div className="live live--off">Live prices off: KITE_API_KEY is not set on the server.</div>
    )
  }

  const market = st.market === 'open' ? 'market open' : st.market === 'pre' ? 'pre-open' : 'market closed'

  if (st.token) {
    return (
      <div className={`live live--on${compact ? ' live--compact' : ''}`} title={st.token_source ?? ''}>
        <span className={`live__dot${st.market === 'open' ? ' live__dot--pulse' : ''}`} />
        Kite live · {market}
        {st.user && !compact && <span className="muted"> · {st.user}</span>}
      </div>
    )
  }

  const submit = async () => {
    setBusy(true)
    setErr(null)
    try {
      await api.liveSession(val)
      setVal('')
      setOpen(false)
      refresh()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={`live live--login${compact ? ' live--compact' : ''}`}>
      <span className="live__dot live__dot--off" />
      Kite not connected today{st.error ? ` (${st.error})` : ''}.{' '}
      {!open ? (
        <button type="button" className="linkbtn" onClick={() => setOpen(true)}>
          Connect
        </button>
      ) : (
        <span className="live__form">
          <a href={st.login_url ?? '#'} target="_blank" rel="noreferrer">
            1. Log in to Kite
          </a>
          <span className="muted">2. paste the URL you land on:</span>
          <input
            value={val}
            onChange={(e) => setVal(e.target.value)}
            placeholder="https://…?request_token=…"
            spellCheck={false}
          />
          <button type="button" className="chip chip--on" disabled={busy || !val} onClick={submit}>
            {busy ? 'Connecting…' : 'Connect'}
          </button>
          {!st.has_secret && <span className="warn">KITE_API_SECRET not set on the server</span>}
          {err && <span className="loss">{err}</span>}
        </span>
      )}
    </div>
  )
}

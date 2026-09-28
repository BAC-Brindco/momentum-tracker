// Live Kite quotes, polled. Display only -- nothing the scan computes reads these.
//
// One status request is shared by every component on the page (module-level promise),
// because the shortlist, the chart and the header all want to know "is there a token
// today" and asking three times is three Kite profile calls.
import { useEffect, useRef, useState } from 'react'
import { api, type LiveQuotes, type LiveStatus } from './api'

let statusPromise: Promise<LiveStatus> | null = null
let statusAt = 0

export function liveStatus(force = false): Promise<LiveStatus> {
  if (force || !statusPromise || Date.now() - statusAt > 60_000) {
    statusAt = Date.now()
    statusPromise = api.liveStatus().catch((e) => {
      statusPromise = null
      throw e
    })
  }
  return statusPromise
}

export function useLiveStatus(): [LiveStatus | null, () => void] {
  const [st, setSt] = useState<LiveStatus | null>(null)
  const [tick, setTick] = useState(0)
  useEffect(() => {
    let alive = true
    liveStatus(tick > 0)
      .then((s) => alive && setSt(s))
      .catch(() => alive && setSt(null))
    return () => {
      alive = false
    }
  }, [tick])
  return [st, () => setTick((n) => n + 1)]
}

/** Poll quotes for `symbols` while the market is open (once when it is closed). */
export function useLiveQuotes(symbols: string[]): {
  data: LiveQuotes | null
  status: LiveStatus | null
  error: string | null
} {
  const [status] = useLiveStatus()
  const [data, setData] = useState<LiveQuotes | null>(null)
  const [error, setError] = useState<string | null>(null)
  const key = symbols.filter(Boolean).join(',')
  const timer = useRef<number | null>(null)

  useEffect(() => {
    setData(null)
    if (!status?.token || !key) return
    let alive = true
    const syms = key.split(',')
    const once = async () => {
      try {
        const q = await api.liveQuotes(syms)
        if (!alive) return
        setData(q)
        setError(null)
        const next = q.market === 'closed' ? null : Math.max(2, status.poll_seconds) * 1000
        if (next) timer.current = window.setTimeout(once, next)
      } catch (e) {
        if (!alive) return
        setError(e instanceof Error ? e.message : String(e))
        timer.current = window.setTimeout(once, 30_000)
      }
    }
    once()
    return () => {
      alive = false
      if (timer.current) window.clearTimeout(timer.current)
    }
  }, [key, status?.token, status?.poll_seconds])

  return { data, status, error }
}

/** Today's date in IST as yyyy-mm-dd, which is how bar times are keyed. */
export function todayIST(): string {
  const now = new Date(Date.now() + (5.5 * 60 + new Date().getTimezoneOffset()) * 60_000)
  const m = String(now.getMonth() + 1).padStart(2, '0')
  const d = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${m}-${d}`
}

import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type LiveScan } from '../lib/api'
import { num } from '../lib/format'

// THE PROVISIONAL LIST: the official scan re-run on today's forming Kite bar.
//
// The "Live scan" workflow writes one row to momentum.live_scan every ~15 minutes of
// the session (momentum/intraday.py). This panel shows the newest one, above the
// official shortlist and visibly separate from it: it answers "if the session closed
// here, what would tonight's scan say", which is a different question from "what
// qualified on closed bars". Volume is volume SO FAR, so volume-confirmed triggers
// fire later in the day here than they will at the close.
//
// Polled once a minute while the market is open; the server row changes every ~15.
const POLL_MS = 60_000

export default function LiveShortlist() {
  const [r, setR] = useState<LiveScan | null>(null)

  useEffect(() => {
    let alive = true
    let timer: number | undefined
    const tick = () => {
      api
        .liveScan()
        .then((x) => {
          if (!alive) return
          setR(x)
          if (x.market !== 'closed') timer = window.setTimeout(tick, POLL_MS)
        })
        .catch(() => alive && setR(null))
    }
    tick()
    return () => {
      alive = false
      if (timer) window.clearTimeout(timer)
    }
  }, [])

  // Nothing for a session that is not today: after the close the official list is
  // the one to read, and yesterday's intraday guess is noise.
  if (!r?.available || !r.current) return null

  const cands = r.candidates ?? []
  const added = new Set(r.added ?? [])
  const at = r.run_at ? r.run_at.slice(11, 16) : ''

  return (
    <section className="panel" id="live-shortlist">
      <header className="panel__head">
        <h2>Live shortlist <span className="muted">(provisional)</span></h2>
        <div className="panel__sub">
          As of {at} IST on today&apos;s forming bar · <strong>{cands.length} names</strong>
          {r.added && r.added.length > 0 && (
            <>
              {' '}· <span className="gain">+{r.added.join(', ')}</span>
            </>
          )}
          {r.dropped && r.dropped.length > 0 && (
            <>
              {' '}· <span className="loss">−{r.dropped.join(', ')}</span>
            </>
          )}
          {r.compared_to && <span className="muted"> vs {r.compared_to}</span>}
          <span className="muted">
            {' '}· {r.quoted ?? '?'} names quoted
            {r.held_out ? `, ${r.held_out} held out (possible ex-date)` : ''}. The official
            list below is the 16:30 IST scan.
          </span>
        </div>
      </header>

      {cands.length === 0 ? (
        <div className="repeats__empty">
          No name fires a timing trigger on the forming bar so far.
        </div>
      ) : (
        <div className="table-wrap">
          <table className="shortlist">
            <thead>
              <tr>
                <th className="num">#</th>
                <th>Symbol</th>
                <th>Sector</th>
                <th className="num">Conv</th>
                <th className="num">Last</th>
                <th className="num">Stop</th>
                <th className="num">Shares</th>
                <th>Signals</th>
              </tr>
            </thead>
            <tbody>
              {cands.map((c) => (
                <tr key={c.isin ?? c.symbol}>
                  <td className="num muted">{c.rank}</td>
                  <td className="sym">
                    {c.isin ? (
                      <Link to={`/snapshot/${encodeURIComponent(c.isin)}`} className="sym__name">
                        {c.symbol}
                      </Link>
                    ) : (
                      <span className="sym__name">{c.symbol}</span>
                    )}
                    {added.has(c.symbol) && (
                      <span className="tag tag--new" title="Entered since the previous run">
                        NEW
                      </span>
                    )}
                  </td>
                  <td>{c.sector ?? '—'}</td>
                  <td className="num">{num(c.conviction, 2)}</td>
                  <td className="num">{num(c.close, 2)}</td>
                  <td className="num">{c.stop != null ? num(c.stop, 2) : '—'}</td>
                  <td className="num">{c.shares ?? '—'}</td>
                  <td>{c.signals.join(', ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

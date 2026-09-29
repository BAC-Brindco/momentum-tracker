import { useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { api, type LiveScan } from '../lib/api'
import { num } from '../lib/format'

// THE INTRADAY SECTION: the official scan re-run on today's forming Kite bar.
//
// The "Live scan" workflow writes one row to momentum.live_scan every ~15 minutes of
// the session (momentum/intraday.py). This shows the newest one, plus the day's
// timeline of which names entered and left at which run -- the same information the
// "shortlist changed" emails carry, so the dashboard is never behind the inbox.
//
// It answers "if the session closed here, what would tonight's scan say", which is a
// different question from the official list's "what qualified on closed bars".
// Volume is volume SO FAR, so volume-confirmed triggers fire later in the day here
// than they will at the close.
//
// Always rendered, even with nothing to show, so its absence is never mistaken for
// "the feature is not there". Polled once a minute outside the closed market.
const POLL_MS = 60_000

export default function LiveShortlist() {
  const [r, setR] = useState<LiveScan | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let alive = true
    let timer: number | undefined
    const tick = () => {
      api
        .liveScan()
        .then((x) => {
          if (!alive) return
          setR(x)
          setFailed(false)
          if (x.market !== 'closed') timer = window.setTimeout(tick, POLL_MS)
        })
        .catch(() => {
          if (!alive) return
          setFailed(true)
          timer = window.setTimeout(tick, POLL_MS)
        })
    }
    tick()
    return () => {
      alive = false
      if (timer) window.clearTimeout(timer)
    }
  }, [])

  const head = (sub: ReactNode) => (
    <header className="panel__head">
      <h2>
        Intraday <span className="muted">(provisional, every 15 min)</span>
      </h2>
      <div className="panel__sub">{sub}</div>
    </header>
  )

  if (failed && !r) {
    return (
      <section className="panel" id="intraday">
        {head('Could not load the intraday scan; retrying every minute.')}
      </section>
    )
  }
  if (!r) return null

  if (!r.available) {
    return (
      <section className="panel" id="intraday">
        {head(
          r.market === 'closed'
            ? 'Market closed. The intraday re-scan runs every 15 minutes, 09:30–15:15 IST, Mon–Fri.'
            : 'No intraday run yet today. The first is at 09:30 IST.',
        )}
      </section>
    )
  }

  const cands = r.candidates ?? []
  const added = new Set(r.current ? r.added ?? [] : [])
  const at = r.run_at ? r.run_at.slice(11, 16) : ''
  const timeline = r.timeline ?? []
  const firstId = timeline[0]?.run_id
  const changes = timeline.filter((x) => x.added.length || x.dropped.length || x.status === 'failed')

  return (
    <section className="panel" id="intraday">
      {head(
        <>
          {r.current ? (
            <>
              Latest run {at} IST on today&apos;s forming bar · <strong>{cands.length} names</strong>
            </>
          ) : (
            <>
              Last session with intraday runs: {r.session_date}, final run {at} IST ·{' '}
              <strong>{cands.length} names</strong>. Today&apos;s runs start at 09:30 IST.
            </>
          )}
          <span className="muted">
            {' '}· {timeline.length} runs {r.current ? 'today' : 'that day'} · {r.quoted ?? '?'} names
            quoted
            {r.held_out ? `, ${r.held_out} held out (possible ex-date)` : ''}. The official list is
            the 16:30 IST scan further down.
          </span>
        </>,
      )}

      {/* The day's path: one line per run that changed the list, oldest first. */}
      <div className="intraday__timeline">
        {changes.length === 0 ? (
          <div className="repeats__empty">
            {timeline.length
              ? `No changes across ${timeline.length} runs: the list has held since the first run.`
              : 'No runs recorded for this session.'}
          </div>
        ) : (
          <ol className="intraday__runs">
            {changes.map((x) => (
              <li key={x.run_id} className="intraday__run">
                <span className="intraday__at">{x.at}</span>
                {x.status === 'failed' ? (
                  <span className="loss" title={x.error ?? ''}>
                    run failed
                  </span>
                ) : (
                  <>
                    {x.added.map((s) => (
                      <span key={`a${s}`} className="gain intraday__sym">
                        +{s}
                      </span>
                    ))}
                    {x.dropped.map((s) => (
                      <span key={`d${s}`} className="loss intraday__sym">
                        −{s}
                      </span>
                    ))}
                    <span className="muted">
                      → {x.n} names{x.run_id === firstId ? ' (first run, vs the official list)' : ''}
                    </span>
                  </>
                )}
              </li>
            ))}
          </ol>
        )}
      </div>

      {cands.length === 0 ? (
        <div className="repeats__empty">No name fires a timing trigger on the forming bar.</div>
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
                      <span className="tag tag--new" title="Entered at the latest run">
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

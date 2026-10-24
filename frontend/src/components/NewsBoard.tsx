import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type NewsBoard as Board } from '../lib/api'
import { num } from '../lib/format'

// NEWS ON THE SHORTLIST: which of today's names are being written about, and how.
//
// Sorted by heat -- the last 24 hours against the name's own 30-day daily average --
// because a small cap with 4 stories when it normally gets none matters more than a
// large cap with its usual 30. Names with no coverage at all sit at the bottom: for a
// small-cap list that is most of them, and it is the honest answer.

function signed(v: number | null, dp = 2): string {
  if (v === null || !Number.isFinite(v)) return '—'
  if (v === 0) return (0).toFixed(dp)
  return `${v > 0 ? '+' : '−'}${Math.abs(v).toFixed(dp)}`
}

export default function NewsBoard() {
  const [b, setB] = useState<Board | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    api.newsBoard().then(setB).catch(() => setFailed(true))
  }, [])

  if (failed || !b || !b.available || b.rows.length === 0) return null

  const rows = [...b.rows].sort((x, y) => {
    const hx = x.heat ?? (x.n_24h > 0 ? Infinity : -1)
    const hy = y.heat ?? (y.n_24h > 0 ? Infinity : -1)
    return hy - hx || y.n_7d - x.n_7d || x.rank - y.rank
  })
  const covered = b.rows.filter((r) => r.n_7d > 0).length

  return (
    <section className="panel newsboard" id="news">
      <header className="panel__head">
        <h2>Shortlist news</h2>
        <div className="panel__sub">
          GDELT articles naming each shortlisted company · {covered} of {b.rows.length} covered in
          the last 7 days
        </div>
      </header>
      <div role="table" aria-label="Shortlist news" className="newsboard__table">
        <div className="newsboard__row newsboard__row--head" role="row">
          <span role="columnheader">Name</span>
          <span role="columnheader" className="num">24h</span>
          <span role="columnheader" className="num" title="24h count over the 30-day daily average">Heat</span>
          <span role="columnheader" className="num" title="Positive / negative stories, 24h">+ / −</span>
          <span role="columnheader" className="num" title="Mean story label over 7 days, −1 to +1">Sent. 7d</span>
          <span role="columnheader">Latest headline</span>
        </div>
        {rows.map((r) => (
          <div key={r.isin} className="newsboard__row" role="row">
            <span role="cell">
              <Link to={`/snapshot/${r.isin}`}>{r.symbol}</Link>
            </span>
            <span role="cell" className="num">{r.n_24h}</span>
            <span role="cell" className="num">
              {r.heat === null ? (r.n_24h > 0 ? 'new' : '—') : `${num(r.heat, 1)}×`}
            </span>
            <span role="cell" className="num">
              {r.n_24h ? `${signed(r.pos_24h, 0)} / ${signed(-r.neg_24h, 0)}` : '—'}
            </span>
            <span role="cell" className="num">{signed(r.sentiment_7d)}</span>
            <span role="cell" className="newsboard__head">
              {r.last_url ? (
                <a href={r.last_url} target="_blank" rel="noreferrer noopener">
                  {r.last_title || r.last_url}
                </a>
              ) : (
                <span className="muted">no coverage in 30 days</span>
              )}
            </span>
          </div>
        ))}
      </div>
    </section>
  )
}

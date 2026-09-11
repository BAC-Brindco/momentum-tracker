import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type RecentResponse } from '../lib/api'

// THE ONE-LINE VERSION of the two-week history, for the dashboard.
//
// The full grid lives at /history. What belongs on the morning screen is only the
// part that changes a decision made from today's shortlist: of the names listed
// today, which ones has the scanner been saying this for days?
//
// A name in its fifth appearance is not a new idea however it renders in the
// shortlist -- it is one that has been available for a week and has not been taken,
// and that is worth knowing BEFORE sizing it rather than after. churn.py already
// marks is_new and days_on_list per row, but days_on_list is a CONSECUTIVE streak and
// breaks on any gap, so a name that qualified six times in nine sessions with two
// gaps reads as "day 1" there. This strip counts total appearances, which is the
// number that says "you have seen this before".
//
// Only names on the LATEST scan are shown (`current`), capped, ranked by frequency.
// Everything else about the window is a page away.

const MAX_CHIPS = 8

export default function RecentRepeats() {
  const [r, setR] = useState<RecentResponse | null>(null)

  useEffect(() => {
    // Silently absent on failure: this is a nicety on a page whose job is the
    // shortlist, and an error box for it would be louder than the information.
    api
      .recentSummary()
      .then(setR)
      .catch(() => setR(null))
  }, [])

  if (!r?.available) return null

  const recurring = r.repeats.filter((n) => n.current).slice(0, MAX_CHIPS)
  const hiddenCount = r.repeats.filter((n) => n.current).length - recurring.length

  return (
    <section className="panel repeats" id="repeats-strip">
      <header className="panel__head">
        <h2>Seen before</h2>
        <div className="panel__sub">
          On today's list and also on earlier sessions · {r.sessions_scanned} of the
          last {r.sessions_in_window} sessions scanned ·{' '}
          <Link to="/history">full two-week grid</Link>
        </div>
      </header>

      {recurring.length === 0 ? (
        <div className="repeats__empty">
          Every name on today's list is appearing for the first time in the last{' '}
          {r.sessions_in_window} sessions.
        </div>
      ) : (
        <div className="repeats__row">
          {recurring.map((n) => (
            <Link
              key={n.isin}
              to={`/snapshot/${encodeURIComponent(n.isin)}`}
              className="chip"
              title={
                `${n.symbol}: on ${n.appearances} of ${r.sessions_scanned} scanned ` +
                `sessions, best rank ${n.best_rank ?? '—'}, current streak ${n.streak}. ` +
                `First seen ${n.first_seen}.`
              }
            >
              <span className="chip__sym">{n.symbol}</span>
              <span className="chip__n">{n.appearances}×</span>
              {/* Many appearances, streak of one: it keeps qualifying and keeps
                  failing to hold. Flagged because it looks identical to a fresh
                  setup on any single morning. */}
              {n.appearances >= 3 && n.streak === 1 && (
                <span className="chip__flag" title="Keeps re-qualifying but never holds two sessions in a row">
                  on/off
                </span>
              )}
            </Link>
          ))}
          {hiddenCount > 0 && (
            <Link to="/history" className="chip chip--more">
              +{hiddenCount} more
            </Link>
          )}
        </div>
      )}
    </section>
  )
}

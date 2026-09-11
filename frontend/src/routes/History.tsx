import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError, type RecentName, type RecentResponse } from '../lib/api'
import { ErrorBox, Loading } from '../components/States'
import { Kpi } from '../components/Kpi'
import { IconList, IconSectors, IconPulse } from '../components/Icons'
import { dateLabel, num } from '../lib/format'

// RECENT RECOMMENDATIONS — the trailing two trading weeks of shortlists.
//
// WHY A PAGE AND NOT A PANEL
// The dashboard answers "what qualifies today" and is deliberately one screen. This
// answers "what has it been saying, and what does it keep saying", which needs a grid
// ten columns wide and up to ninety rows deep. On the dashboard that would push the
// shortlist below the fold to serve a question nobody asks every morning. The
// dashboard carries the one-line version (RecentRepeats) and links here.
//
// GAPS ARE RENDERED, NOT CLOSED
// A session with no successful scan gets its own greyed column saying so. This is the
// whole reason the window is trading sessions rather than scans: if missing runs were
// dropped, a week the scanner never ran would look like a week nothing qualified, and
// those are opposite conclusions. The coverage line states the denominator every
// appearance count is out of.

const SESSION_CHOICES = [10, 20, 40]

function RankCell({
  rank,
  scanned,
  retained,
}: {
  rank: number | null | undefined
  scanned: boolean
  retained: boolean
}) {
  // Three states, not two. "Did not qualify", "was never asked" and "we no longer
  // keep the answer" must not render identically. An empty cell in a scanned,
  // retained column is a real negative; in an unscanned one it is no information at
  // all; in a pruned one the scan DID produce names we simply do not hold. Reading
  // any of the last two as the first is how a missed cron job or a retention window
  // becomes "the setup stopped working".
  if (!scanned || !retained) return <td className="grid__cell grid__cell--unscanned" />
  if (rank == null) return <td className="grid__cell grid__cell--absent" />
  // Top-10 ranks are tinted so a row's shape is readable at a glance -- the question
  // being scanned for is "did it stay near the top", not the exact integer.
  const tier = rank <= 3 ? 'a' : rank <= 10 ? 'b' : 'c'
  return (
    <td className={`grid__cell grid__cell--hit grid__cell--${tier}`} title={`rank ${rank}`}>
      {rank}
    </td>
  )
}

function RepeatsTable({ rows, scanned }: { rows: RecentName[]; scanned: number }) {
  if (rows.length === 0) {
    return (
      <div className="flows__empty">
        No name appeared on more than one session in this window.
      </div>
    )
  }
  return (
    <div className="table-wrap">
      <table className="dtable">
        <thead>
          <tr>
            <th>Symbol</th>
            <th>Sector</th>
            <th
              className="num"
              title="Scanned sessions this name qualified on, gaps included. Out of the sessions that actually ran."
            >
              Times
            </th>
            <th className="num">of {scanned}</th>
            <th
              className="num"
              title="Consecutive run ending at its most recent appearance. Breaks on any gap — a name that dropped off and came back is a fresh setup, not a continuation."
            >
              Streak
            </th>
            <th className="num" title="Best rank reached in the window">
              Best
            </th>
            <th className="num" title="Worst rank held while still on the list">
              Worst
            </th>
            <th>Last seen</th>
            <th>Latest signals</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.isin} className={r.current ? 'repeat--current' : undefined}>
              <td className="strong">
                <Link to={`/snapshot/${encodeURIComponent(r.isin)}`}>{r.symbol}</Link>
                {r.current && (
                  <span className="tag tag--on" title="Also on the most recent scan">
                    today
                  </span>
                )}
              </td>
              <td className="muted">{r.sector ?? '—'}</td>
              <td className="num strong">{r.appearances}</td>
              <td className="num muted">{r.appearance_pct === null ? '—' : `${num(r.appearance_pct, 0)}%`}</td>
              <td className="num">
                {r.streak}
                {/* The informative disagreement: many appearances with a streak of 1
                    is a name that keeps re-qualifying and keeps failing to hold. */}
                {r.appearances >= 3 && r.streak === 1 && (
                  <span className="tag tag--warn" title="Keeps re-qualifying but never holds two sessions in a row">
                    on/off
                  </span>
                )}
              </td>
              <td className="num">{r.best_rank ?? '—'}</td>
              <td className="num muted">{r.worst_rank ?? '—'}</td>
              <td className="muted">{dateLabel(r.last_seen)}</td>
              <td className="muted">
                {(r.latest?.signal_labels ?? []).join(', ') || '—'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function History() {
  const [days, setDays] = useState(10)
  const [r, setR] = useState<RecentResponse | null>(null)
  const [err, setErr] = useState<{ status?: number; message: string } | null>(null)
  const [loading, setLoading] = useState(true)
  const [allNames, setAllNames] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setErr(null)
    try {
      setR(await api.recent(days))
    } catch (e) {
      const ae = e as ApiError
      setErr({ status: ae.status, message: ae.message ?? String(e) })
    } finally {
      setLoading(false)
    }
  }, [days])

  useEffect(() => {
    void load()
  }, [load])

  // Columns are newest-first, matching the sessions array, so the most recent session
  // is the one you read without scrolling.
  const columns = useMemo(() => r?.sessions ?? [], [r])
  const gridRows = useMemo(() => {
    if (!r) return []
    // This page always requests the FULL view, so `names` is present. Defaulted
    // anyway because the type admits a summary response.
    return allNames ? r.names ?? [] : r.repeats
  }, [r, allNames])

  if (loading) return <Loading what="the last two weeks of scans" />
  if (err) return <ErrorBox error={err} onRetry={() => void load()} />
  if (!r) return <ErrorBox error={{ message: 'no data returned' }} onRetry={load} />

  if (!r.available) {
    return (
      <section className="panel">
        <header className="panel__head">
          <h2>Recent recommendations</h2>
        </header>
        <div className="flows__empty">
          {r.reason ?? 'no successful scan in this window'} — run{' '}
          <code>momentum recompute-scan</code>.
        </div>
      </section>
    )
  }

  const missing = r.missing_dates ?? []
  const pruned = r.pruned_dates ?? []

  return (
    <>
      <section className="kpi-row" aria-label="Window coverage">
        <Kpi
          lead
          icon={<IconPulse />}
          label="Window"
          value={`${r.sessions_scanned} / ${r.sessions_in_window}`}
          sub={
            <>
              sessions scanned · {dateLabel(r.from)} → {dateLabel(r.to)}
            </>
          }
          tone={missing.length > 0 || pruned.length > 0 ? 'warn' : 'neutral'}
        />
        <Kpi
          icon={<IconList />}
          label="Distinct names"
          value={String(r.counts?.distinct_names ?? 0)}
          sub={`${r.counts?.one_off_names ?? 0} appeared once only`}
        />
        <Kpi
          icon={<IconSectors />}
          label="Repeat names"
          value={String(r.counts?.repeat_names ?? 0)}
          sub={`most frequent appeared ${r.counts?.max_appearances ?? 0}×`}
        />
      </section>

      {/* The denominator, stated once and prominently. Every count on this page is
          out of the sessions that RAN, and the two numbers differ here. */}
      <div
        className={`banner banner--${
          missing.length > 0 || pruned.length > 0 ? 'warn' : 'info'
        }`}
      >
        {r.coverage_note}
        {missing.length > 0 && (
          <>
            {' '}
            Not run: {missing.map((d) => dateLabel(d)).join(', ')}.
          </>
        )}
        {pruned.length > 0 && (
          <>
            {' '}
            Rows no longer retained: {pruned.map((d) => dateLabel(d)).join(', ')}.
          </>
        )}
      </div>

      <section className="panel" id="repeats">
        <header className="panel__head">
          <h2>Names that came back</h2>
          <div className="panel__sub">
            Appeared on two or more of the {r.sessions_counted} sessions with retained
            rows, most frequent first, then by best rank reached
          </div>
          <div className="trend__controls">
            <div className="seg" role="group" aria-label="Window length">
              {SESSION_CHOICES.map((n) => (
                <button
                  key={n}
                  type="button"
                  className={`seg__btn${days === n ? ' seg__btn--on' : ''}`}
                  onClick={() => setDays(n)}
                  title={`The last ${n} trading sessions`}
                >
                  {n}d
                </button>
              ))}
            </div>
          </div>
        </header>
        <RepeatsTable rows={r.repeats} scanned={r.sessions_counted ?? 0} />
        <div className="trend__note">{r.notes?.appearances_vs_streak}</div>
      </section>

      <section className="panel" id="grid">
        <header className="panel__head">
          <h2>Session grid</h2>
          <div className="panel__sub">
            Cell shows the rank the name held on that session. Blank means it did not
            qualify; a greyed column means no scan ran.
          </div>
          <div className="trend__controls">
            <div className="seg" role="group" aria-label="Rows shown">
              <button
                type="button"
                className={`seg__btn${!allNames ? ' seg__btn--on' : ''}`}
                onClick={() => setAllNames(false)}
                title="Only names that appeared more than once"
              >
                Repeats ({r.counts?.repeat_names ?? 0})
              </button>
              <button
                type="button"
                className={`seg__btn${allNames ? ' seg__btn--on' : ''}`}
                onClick={() => setAllNames(true)}
                title="Every name that appeared at all in the window"
              >
                All ({r.counts?.distinct_names ?? 0})
              </button>
            </div>
          </div>
        </header>

        <div className="table-wrap">
          <table className="dtable grid">
            <thead>
              <tr>
                <th className="grid__namecol">Symbol</th>
                <th className="num">×</th>
                {columns.map((c) => (
                  <th
                    key={c.trade_date}
                    className={`num grid__datecol${
                      c.scanned && c.rows_retained ? '' : ' grid__datecol--unscanned'
                    }`}
                    title={
                      !c.scanned
                        ? c.status === 'failed'
                          ? 'the scan ran and failed'
                          : 'no scan ran for this session'
                        : !c.rows_retained
                          ? `the scan produced ${c.recorded_candidates ?? '?'} candidates, ` +
                            'but the rows are no longer retained this far back — ' +
                            'this session is excluded from the counts'
                          : `${c.candidates} candidates · regime ${c.regime_state ?? '—'}`
                    }
                  >
                    {c.trade_date.slice(5)}
                    <span className="grid__n">
                      {!c.scanned ? '—' : c.rows_retained ? c.candidates : 'pruned'}
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {gridRows.map((n) => (
                <tr key={n.isin}>
                  <td className="grid__namecol strong">
                    <Link to={`/snapshot/${encodeURIComponent(n.isin)}`}>{n.symbol}</Link>
                  </td>
                  <td className="num strong">{n.appearances}</td>
                  {columns.map((c) => (
                    <RankCell
                      key={c.trade_date}
                      rank={n.ranks[c.trade_date]}
                      scanned={c.scanned}
                      retained={c.rows_retained}
                    />
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="trend__note">{r.notes?.entries}</div>
      </section>
    </>
  )
}

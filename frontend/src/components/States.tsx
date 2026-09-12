import { Link } from 'react-router-dom'

// Loading / error / empty. The empty state carries the command to fix it -- an empty
// dashboard with no explanation sends the operator looking for a bug when the answer
// is "the scan has not been run yet".

/** A skeleton of the dashboard, not a spinner.
 *
 * A spinner says "something is happening"; a skeleton says "four cards and a table
 * are arriving", which is more useful and -- because the shapes match what replaces
 * them -- stops the layout jumping when the real thing lands. The jump is the part
 * people actually notice.
 */
export function DashboardSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the dashboard">
      <div className="skel-kpis">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="skel skel-card" />
        ))}
      </div>
      <div className="skel skel-panel" />
      <div className="skel skel-panel" style={{ height: 320 }} />
      <span className="state__sr">Loading today&apos;s scan…</span>
    </div>
  )
}

export function Loading({ what = 'data' }: { what?: string }) {
  return (
    <div className="state state--loading" role="status">
      <div className="spinner" aria-hidden />
      <div>Loading {what}…</div>
    </div>
  )
}

export function ErrorBox({
  error,
  onRetry,
}: {
  error: { status?: number; message: string }
  onRetry?: () => void
}) {
  const forbidden = error.status === 403
  return (
    <div className="state state--error" role="alert">
      <div className="state__title">
        {forbidden ? 'Not served: security is not verified' : 'Could not load'}
      </div>
      <div className="state__body">{error.message}</div>
      {forbidden && (
        <div className="state__hint">
          The scanner only serves securities whose{' '}
          <code>silver.security_quality.status</code> is <code>verified</code>. Resolve
          the open item in the pipeline (<code>nse-eod review-queue list</code>) and it
          will appear here.
        </div>
      )}
      <div className="state__actions">
        {onRetry && (
          <button className="btn" onClick={onRetry}>
            Retry
          </button>
        )}
        <Link className="btn btn--ghost" to="/">
          Back to dashboard
        </Link>
      </div>
    </div>
  )
}

export function EmptyScan({ hint }: { hint?: string }) {
  return (
    <div className="state state--empty">
      <div className="state__title">No scan computed yet</div>
      <div className="state__body">
        The momentum tables are empty for the latest session. Run the scan after the
        pipeline&apos;s nightly job (~19:00 IST):
      </div>
      <pre className="state__code">{hint ?? 'momentum recompute-scan'}</pre>
      <div className="state__hint">
        The scan reads the pipeline&apos;s gold panel read-only and writes only the{' '}
        <code>momentum</code> schema.
      </div>
    </div>
  )
}

export function NoCandidates({ counts }: { counts?: { gated_rows: number; strong_rs_rows: number } }) {
  return (
    <div className="state state--empty">
      <div className="state__title">No candidates today</div>
      <div className="state__body">
        {counts
          ? `${counts.gated_rows} securities passed the liquidity gate and ${counts.strong_rs_rows} cleared the RS cut, but none fired a timing trigger.`
          : 'No security fired a timing trigger on the latest session.'}
      </div>
      <div className="state__hint">
        This is a normal outcome — breakouts and pullback triggers are meant to be
        rare. It is not an error.
      </div>
    </div>
  )
}

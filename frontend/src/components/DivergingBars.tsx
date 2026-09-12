import { num } from '../lib/format'

// DIVERGING BARS around a centre zero axis. Gain right, loss left.
//
// WHAT THIS REPLACES AND WHY
// Both sector medians and FPI sectoral flows were grids of small tinted cards: one
// tile per sector, the value inside, an arrow underneath. Twelve of those look
// identical at a glance, so the SIGN had to be read rather than seen, and the
// ordering carried no information because a grid has no axis.
//
// Against a centre line the shape of the day is the first thing on screen: how much
// is on each side, how far the extremes reach, where the balance sits. That is the
// question both panels exist to answer, and a card grid cannot answer it at all.
//
// The axis is drawn rather than implied, because a bar without a visible zero is
// just a bar of some length.

export interface DivergingRow {
  key: string
  name: string
  value: number | null
  /** Rendered at the right. Keeps units with the panel that owns them (% or ₹ cr). */
  display: string
  note?: string
  title?: string
  dim?: boolean
  onClick?: () => void
}

export default function DivergingBars({
  rows,
  ariaLabel,
}: {
  rows: DivergingRow[]
  ariaLabel: string
}) {
  // Scaled to the largest absolute value present, so the widest bar always reaches
  // the edge. A fixed scale would render a quiet day as twelve invisible slivers and
  // a violent one as twelve pegged bars.
  const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.value ?? 0)))

  return (
    <div role="table" aria-label={ariaLabel}>
      {rows.map((r) => {
        const v = r.value ?? 0
        const pos = v >= 0
        // Half the track per side, so a bar's length is comparable across the axis.
        const w = (Math.abs(v) / max) * 50
        return (
          <div
            className="divrow"
            key={r.key}
            role="row"
            title={r.title}
            onClick={r.onClick}
            style={{
              cursor: r.onClick ? 'pointer' : undefined,
              opacity: r.dim ? 0.55 : undefined,
            }}
          >
            <span className="divrow__name" role="cell">
              {r.name}
              {r.note && <span className="muted"> {r.note}</span>}
            </span>
            <span className="divtrack" role="cell">
              {r.value !== null && (
                <span
                  className={`divbar-seg divbar-seg--${pos ? 'gain' : 'loss'}`}
                  style={{ width: `${w}%` }}
                />
              )}
            </span>
            <span
              className={`divrow__value divrow__value--${pos ? 'gain' : 'loss'}`}
              role="cell"
            >
              {r.value === null ? '—' : r.display}
            </span>
          </div>
        )
      })}
    </div>
  )
}

/** Signed percent, in the panel's own notation. */
export function signedPct(v: number | null, dp = 2): string {
  if (v === null) return '—'
  return `${v >= 0 ? '+' : '−'}${num(Math.abs(v), dp)}%`
}

/** Signed rupee crore. Negative is net selling, which the panel says in words. */
export function signedCr(v: number | null): string {
  if (v === null) return '—'
  return `${v >= 0 ? '+' : '−'}₹${num(Math.abs(v), 0)} cr`
}

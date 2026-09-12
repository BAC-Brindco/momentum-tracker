import { useEffect, useRef, type ReactNode } from 'react'

import { countUp } from '../lib/motion'

/** A number that counts up to its value on arrival.
 *
 * Reserved for the one or two figures a view is actually ABOUT -- breadth, prospective
 * heat. Animating every number on a dense screen turns a dashboard into a slot
 * machine, and a price that rolls is a price you cannot read.
 *
 * The element is rendered with its FINAL text and then animated over, so if the
 * timeline never runs -- reduced motion, a JS failure -- the correct number is already
 * on screen rather than a zero.
 */
export function CountValue({
  value,
  format,
}: {
  value: number | null
  format: (n: number) => string
}) {
  const ref = useRef<HTMLSpanElement | null>(null)
  useEffect(() => {
    if (ref.current && value !== null) countUp(ref.current, value, format)
    // `format` is stable per call site; re-running on identity changes would restart
    // the count on every parent render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value])
  return <span ref={ref}>{value === null ? '—' : format(value)}</span>
}

// Shared KPI-card primitive (inspiration B: icon, label, big value, coloured
// sub-line). Used by the regime strip (market call) and the risk footer
// (prospective heat / candidates / largest sector) so both read as the same
// visual family even though they come from two different API payloads.

export type Tone = 'good' | 'warn' | 'bad' | 'neutral' | 'muted'

export function Kpi({
  icon,
  label,
  value,
  sub,
  tone = 'neutral',
  badge,
  badgeTitle,
  lead = false,
}: {
  icon?: ReactNode
  label: ReactNode
  value: ReactNode
  sub?: ReactNode
  tone?: Tone
  badge?: string
  badgeTitle?: string
  lead?: boolean
}) {
  return (
    <div className={`kpi kpi--${tone}${lead ? ' kpi--lead' : ''}`}>
      {icon && (
        <div className="kpi__icon" aria-hidden>
          {icon}
        </div>
      )}
      <div className="kpi__label">{label}</div>
      <div className="kpi__value">
        {value}
        {badge && (
          <span className="kpi__badge" title={badgeTitle}>
            {badge}
          </span>
        )}
      </div>
      {sub && <div className="kpi__sub">{sub}</div>}
    </div>
  )
}

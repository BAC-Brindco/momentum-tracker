import type { ReactNode } from 'react'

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

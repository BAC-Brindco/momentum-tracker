// Formatting only. No arithmetic that affects a decision -- every number displayed
// here was computed in the backend.

const NBSP = ' '

/** Indian rupee, Indian digit grouping (lakh/crore), no decimals by default. */
export function inr(v: number | null | undefined, decimals = 0): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `₹${NBSP}${v.toLocaleString('en-IN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })}`
}

/** Large rupee amounts in crore, which is how an Indian desk reads ADV and turnover. */
export function crore(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  const cr = v / 1e7
  if (cr >= 100) return `₹${NBSP}${Math.round(cr).toLocaleString('en-IN')}${NBSP}cr`
  return `₹${NBSP}${cr.toFixed(1)}${NBSP}cr`
}

export function num(v: number | null | undefined, decimals = 2): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return v.toLocaleString('en-IN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })
}

/** A fraction (0.043) as a percentage string (+4.3%). */
export function pct(v: number | null | undefined, decimals = 1, signed = false): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  const s = (v * 100).toFixed(decimals)
  return `${signed && v > 0 ? '+' : ''}${s}%`
}

/** An already-percentage number (60.55) as a percentage string. */
export function pctRaw(v: number | null | undefined, decimals = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `${v.toFixed(decimals)}%`
}

/** RS percentile shown as a whole-number rank-ish figure, e.g. 95. */
export function pctile(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `${Math.round(v * 100)}`
}

export function shares(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return Math.round(v).toLocaleString('en-IN')
}

export function dateLabel(iso: string | null | undefined): string {
  if (!iso) return '—'
  const [y, m, d] = iso.split('-').map(Number)
  if (!y || !m || !d) return iso
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
  return `${String(d).padStart(2, '0')} ${months[m - 1]} ${y}`
}

export const REGIME_LABEL: Record<string, string> = {
  risk_on: 'Risk on',
  neutral: 'Neutral',
  risk_off: 'Risk off',
  unknown: 'Unknown',
}

/** Human text for a breach flag. The raw keys are not self-explanatory in a table. */
export const BREACH_LABEL: Record<string, string> = {
  max_position_pct: 'position size cap',
  sector_cap: 'sector cap',
  regime_risk_off: 'risk-off: no size',
  one_r_exceeds_risk_budget: '1R > risk budget',
  invalid_one_r: 'invalid stop',
  no_entry_reference: 'no entry reference',
}

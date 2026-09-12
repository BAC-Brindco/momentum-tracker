// Formatting only. No arithmetic that affects a decision -- every number displayed
// here was computed in the backend.

const NBSP = ' '

/** Indian rupee, Indian digit grouping (lakh/crore), no decimals by default. */
/**
 * Coerce a value the API contract promises is an array. Non-fatal by design.
 *
 * WHY THIS EXISTS. momentum.candidate.breach_flags is jsonb and signals is text[].
 * psycopg returns a Python list for BOTH, so a loader that picks its SQL literal from
 * the Python value rather than the target column can write '{}' into the jsonb column
 * -- a valid empty OBJECT. Postgres accepts it silently and React then dies on
 * `.map is not a function`, which unmounts the whole tree and renders a black page.
 *
 * A wrong shape should cost one missing cell, not the entire dashboard. The warning
 * keeps it visible rather than silently swallowed, because a field quietly rendering
 * as empty is its own kind of lie.
 */
export function asArray<T>(v: unknown, field = 'field'): T[] {
  if (Array.isArray(v)) return v as T[]
  if (v == null) return []
  console.warn(`[asArray] ${field} is ${typeof v}, expected an array:`, v)
  return []
}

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

/** Share counts in Indian units, for the volume axis.
 *
 * A desk in Mumbai reads turnover in lakhs and crores, not in the K/M/B that
 * lightweight-charts' built-in 'volume' format produces -- and that built-in is
 * unreachable here anyway, because the chart sets a global priceFormatter that
 * overrides it and was rendering share counts as "100000.00".
 */
export function shareCount(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  if (a >= 1e7) return `${(v / 1e7).toFixed(a >= 1e8 ? 0 : 1)} cr`
  if (a >= 1e5) return `${(v / 1e5).toFixed(a >= 1e6 ? 0 : 1)} L`
  if (a >= 1e3) return `${(v / 1e3).toFixed(0)}K`
  return String(Math.round(v))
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

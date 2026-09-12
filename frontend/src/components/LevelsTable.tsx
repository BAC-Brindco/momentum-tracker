import type { SRLevels } from '../lib/api'
import { num } from '../lib/format'

// The swatch is literally the colour of the line the row controls. These are DOM
// elements, not canvas, so they read the token directly and restyle on a theme change
// with no JavaScript involved at all.
const SUPPORT_COLOR = 'var(--chart-sr-support)'
const RESISTANCE_COLOR = 'var(--chart-sr-resist)'

// The zones behind the dotted lines on the chart.
//
// WHY A TABLE AND NOT JUST THE LINES
// A line at 597 tells you a level is there and nothing about what it is standing for.
// Two touches from last month and seven spread across the year are different pieces of
// evidence, and on the chart they look identical. So the count, the dates and the
// width live here, next to the line, where they can be judged.
//
// Distance is shown in ATR as well as percent because that is the number that says
// whether a level is in play: 6% away means something different for a name that moves
// 1% a day than for one that moves 5%.
//
// THE ABSENCE OF RESISTANCE IS INFORMATION
// For a momentum shortlist most names sit at or near 52-week highs, so there is
// genuinely nothing overhead and the table shows support only. That is worth saying
// out loud rather than leaving as an empty half of a table, because "no resistance
// found" and "resistance not computed" look the same on screen.

export default function LevelsTable({
  levels,
  hidden,
  onToggle,
  onToggleAll,
}: {
  levels?: SRLevels
  // Zone ids currently hidden from the chart. Owned by PriceChart, which draws the
  // lines -- the table is the control surface, not the source of truth, so the row
  // and the line can never disagree about what is showing.
  hidden?: Set<number>
  onToggle?: (id: number) => void
  onToggleAll?: (show: boolean) => void
}) {
  if (!levels) return null

  if (!levels.available) {
    return (
      <div className="levels levels--empty">
        <span className="levels__title">Support / resistance</span>
        <span className="muted">
          {levels.reason ?? 'no zones found'}
          {levels.dropped_too_far
            ? ` — ${levels.dropped_too_far} zone(s) found but too far from price to matter`
            : ''}
        </span>
      </div>
    )
  }

  const { zones } = levels
  const noResistance = (levels.resistance_count ?? 0) === 0
  const hiddenSet = hidden ?? new Set<number>()
  const shownCount = zones.filter((z) => !hiddenSet.has(z.id)).length

  return (
    <div className="levels">
      <div className="levels__head">
        <span className="levels__title">Support / resistance</span>
        <span className="levels__sub">
          {levels.pivots_found} swing pivots over {levels.lookback_sessions} sessions ·
          clustered within {num(levels.tolerance, 2)} (0.75 ATR)
          {levels.dropped_too_far ? ` · ${levels.dropped_too_far} too far, dropped` : ''}
        </span>
        {onToggleAll && zones.length > 1 && (
          <button
            type="button"
            className="seg__btn seg__btn--solo levels__all"
            onClick={() => onToggleAll(shownCount !== zones.length)}
            title="Show or hide every zone at once"
          >
            {shownCount === zones.length ? 'hide all' : `show all ${zones.length}`}
          </button>
        )}
      </div>

      {noResistance && (
        <div className="levels__none">
          No resistance in the window — every confirmed pivot is below the close. For a
          name at its highs that is expected, not missing data.
        </div>
      )}

      <table className="dtable levels__table">
        <thead>
          <tr>
            <th
              className="levels__eye"
              title="Click any row to show or hide that single zone on the chart"
            >
              on
            </th>
            <th>Zone</th>
            <th className="num">Range</th>
            <th className="num" title="Width of the zone as a share of price. Price turns in a region, not at a number.">
              Width
            </th>
            <th className="num" title="Confirmed swing pivots that formed this zone, and whether they were highs or lows">
              Touches
            </th>
            <th className="num" title="Distance from the last close, in ATRs — whether the level is in play today">
              Away
            </th>
            <th>Last touch</th>
          </tr>
        </thead>
        <tbody>
          {zones.map((z) => {
            const off = hiddenSet.has(z.id)
            return (
            <tr
              key={z.id}
              className={`levels__row${off ? ' levels__row--off' : ''}`}
              onClick={onToggle ? () => onToggle(z.id) : undefined}
              title={onToggle ? (off ? 'Show this zone on the chart' : 'Hide this zone') : undefined}
            >
              <td className="levels__eye">
                <span
                  className={`dotbox${off ? '' : ' dotbox--on'}`}
                  style={
                    off
                      ? undefined
                      : {
                          background:
                            z.kind === 'support' ? SUPPORT_COLOR : RESISTANCE_COLOR,
                          borderColor:
                            z.kind === 'support' ? SUPPORT_COLOR : RESISTANCE_COLOR,
                        }
                  }
                  aria-hidden
                />
              </td>
              <td>
                <span className={`lvl lvl--${z.kind}`}>
                  {z.kind === 'support' ? 'Support' : 'Resistance'}
                </span>
                {z.flipped && (
                  <span
                    className="tag tag--thin"
                    title={
                      z.kind === 'support'
                        ? 'Built from swing HIGHS that price has since cleared — former resistance. That price now sits above them is a fact; whether they hold as support is not a claim this makes.'
                        : 'Built from swing LOWS that price has since lost — former support.'
                    }
                  >
                    flipped
                  </span>
                )}
              </td>
              <td className="num">
                {num(z.lo, 2)} – {num(z.hi, 2)}
              </td>
              <td className="num muted">{z.width_pct === null ? '—' : `${num(z.width_pct, 1)}%`}</td>
              <td className="num">
                <strong>{z.touches}</strong>
                <span className="muted" title={`${z.from_highs} swing high(s), ${z.from_lows} swing low(s)`}>
                  {' '}
                  {z.from_highs}H/{z.from_lows}L
                </span>
              </td>
              <td className={`num ${z.dist_atr >= 0 ? 'loss' : 'gain'}`}>
                {z.dist_atr >= 0 ? '+' : '−'}
                {num(Math.abs(z.dist_atr), 1)} ATR
                <span className="muted"> ({num(Math.abs(z.dist_pct), 1)}%)</span>
              </td>
              <td className="muted" title={z.pivots.map((p) => `${p.date} ${p.kind} ${p.price}`).join('\n')}>
                {z.last_touch}
                <span className="muted"> · {z.sessions_since_touch}d</span>
              </td>
            </tr>
            )
          })}
        </tbody>
      </table>

      <div className="levels__note">
        {levels.notes?.subjectivity} {levels.notes?.lag}
      </div>
    </div>
  )
}

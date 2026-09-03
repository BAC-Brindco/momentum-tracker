import type { Candidate } from '../lib/api'

// THE SIGNALS COLUMN, REDESIGNED
//
// The old version rendered every fired cell as an identical grey-or-blue chip,
// side by side, with the timing/context distinction carried only by a background
// colour nothing on screen explained. Reading it required knowing that "Breakout"
// is a trigger and "TS mom" is not — which is the single most important thing about
// a row and was the least visible.
//
// What changed:
//   * the TRIGGER is stated first and prominently — it is the reason the name is on
//     the list at all;
//   * context cells are demoted to a muted suffix, not a peer chip;
//   * a name firing two triggers reads as "2 triggers", because that is a materially
//     stronger row than one trigger and the old layout made them look the same;
//   * DIP moves out of the symbol column and next to the trigger it belongs to,
//     since "Pullback" IS the dip trigger.

const TRIGGER_HINT: Record<string, string> = {
  donchian55:
    'Highest close of 55 bars, clearing the prior 55-day high by at least 0.25 ATR, on 2x median volume, not a circuit day.',
  ma_crossover:
    'SMA20 crossed above SMA100 on this bar (the cross itself, not the state), with close above SMA200.',
  pullback:
    'Dip inside an uptrend: above a rising SMA200, a 5-day low at rising SMA20/50, RSI(2) crossing up through 10. Stop sits under the swing low.',
  squeeze:
    'Volatility contraction then expansion: ATR tightened to =70% of 20 bars ago, price broke the prior 20-day high on 1.5x median volume.',
}

const CONTEXT_HINT: Record<string, string> = {
  ts_momentum:
    '90-day return (skipping the last week) is positive. Context only — it does not qualify a candidate, it adds conviction.',
}

export default function SignalCell({ c }: { c: Candidate }) {
  const triggers = c.signals
    .map((name, i) => ({ name, label: c.signal_labels[i] }))
    .filter((x) => c.timing_signals.includes(x.name))
  const context = c.signals
    .map((name, i) => ({ name, label: c.signal_labels[i] }))
    .filter((x) => !c.timing_signals.includes(x.name))

  return (
    <div className="sigcell">
      <div className="sigcell__triggers">
        {triggers.length > 1 && (
          <span className="sigcell__count" title="More than one independent trigger fired on this bar">
            {triggers.length}×
          </span>
        )}
        {triggers.map((t) => (
          <span
            key={t.name}
            className={`trigger${t.name === 'pullback' ? ' trigger--dip' : ''}`}
            title={TRIGGER_HINT[t.name] ?? t.label}
          >
            {t.label}
            {t.name === 'pullback' && <span className="trigger__tag">dip</span>}
          </span>
        ))}
        {triggers.length === 0 && <span className="muted">—</span>}
      </div>

      {context.length > 0 && (
        <div className="sigcell__context">
          {context.map((x) => (
            <span key={x.name} title={CONTEXT_HINT[x.name] ?? x.label}>
              + {x.label}
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

export function SignalLegend() {
  return (
    <div className="legend">
      <span className="legend__item">
        <span className="trigger">Trigger</span>
        <span>fired on this bar — the reason the name is listed</span>
      </span>
      <span className="legend__item">
        <span className="legend__ctx">+ Context</span>
        <span>adds conviction only, never qualifies a candidate</span>
      </span>
      <span className="legend__item">
        <span className="trigger trigger--dip">
          Pullback<span className="trigger__tag">dip</span>
        </span>
        <span>buys weakness inside an uptrend</span>
      </span>
      <span className="legend__item">
        <span className="sigcell__count">2×</span>
        <span>two independent triggers on the same bar</span>
      </span>
    </div>
  )
}

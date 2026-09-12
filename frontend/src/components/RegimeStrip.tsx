import type { Regime } from '../lib/api'
import { REGIME_LABEL, dateLabel, num, pct, pctRaw } from '../lib/format'

// THE REGIME BLOCK — the one bold element on the dashboard.
//
// It earns that, and nothing else does, because the risk multiplier printed here
// scales every position size below it. When it reads 0.00 every rupee figure on the
// page is zero, and a quiet card of the same weight as three others cannot explain
// why. So: one dark panel, the state at display size, the multiplier in mono, and a
// dial showing where that multiplier sits in its own range.
//
// WHY A DIAL AND NOT JUST THE NUMBER
// "x0.50" reads as half only once you know the range is 0 to 1. The track states the
// range, the pin states the position, and the pair is legible at a glance from across
// a desk. It is the one piece of drawn chrome in the app.
//
// The three inputs are NOT peers of the call. They are what produced it, so they sit
// beside it as a quiet stat row divided by rules, never as three more equal cards.

function toneClass(verdict: string | null | undefined): string {
  if (verdict === 'risk_on') return 'stat__value--gain'
  if (verdict === 'risk_off') return 'stat__value--loss'
  return ''
}

const VERDICT_READ: Record<string, string> = {
  risk_on: 'reads risk on',
  neutral: 'reads neutral',
  risk_off: 'reads risk off',
}

export default function RegimeStrip({ r }: { r: Regime }) {
  // Clamped: a multiplier outside 0..1 would push the pin off the track and
  // misreport silently rather than look wrong.
  const mult = Math.max(0, Math.min(1, r.risk_multiplier ?? 0))
  const pinPct = `${mult * 100}%`

  return (
    <>
      <section className="regime" aria-label="Market regime">
        <div className="regime__panel">
          <div className="regime__label">
            Regime{r.as_of ? `, as of ${dateLabel(r.as_of)}` : ''}
          </div>
          <div className="regime__state">{REGIME_LABEL[r.state] ?? r.state}</div>
          <div className="regime__mult">
            &times;{num(r.risk_multiplier, 2)} risk multiplier
          </div>

          <div className="dial">
            <div
              className="dial__track"
              role="img"
              aria-label={`Risk multiplier ${num(r.risk_multiplier, 2)} of a maximum of 1.00`}
            >
              <div className="dial__fill" style={{ width: pinPct }} />
              <div className="dial__pin" style={{ left: pinPct }} />
            </div>
            <div className="dial__ends">
              <span>0.00</span>
              <span>1.00</span>
            </div>
          </div>

          {/* The two legs that produced the call, each with its own read. A bare
              "Neutral" cannot distinguish trend and breadth actively contradicting
              each other from both being middling, and those are different markets. */}
          <div className="regime__legs">
            <div className="regime__leg">
              <span>Trend, {r.benchmark} vs 200dma</span>
              <span className="regime__read">
                {r.trend_verdict ? VERDICT_READ[r.trend_verdict] : 'not measurable'}
              </span>
            </div>
            <div className="regime__leg">
              <span>Breadth above 200dma</span>
              <span className="regime__read">
                {r.breadth_verdict ? VERDICT_READ[r.breadth_verdict] : 'not measurable'}
              </span>
            </div>
            <div className="regime__leg">
              <span>
                {r.mixed ? 'Inputs disagree' : 'Inputs agree'}, policy {r.policy}
              </span>
              <span className="regime__read">
                {r.mixed ? 'call is a compromise' : 'call is a consensus'}
              </span>
            </div>
          </div>
        </div>

        <div className="statrow">
          <div className="stat">
            <span className="stat__label">{r.benchmark} vs 200dma</span>
            <span className={`stat__value ${toneClass(r.trend_verdict)}`}>
              {pct(r.index_vs_200dma, 2, true)}
            </span>
            <span className="stat__note">
              {r.index_rising === null
                ? '200dma slope unknown'
                : r.index_rising
                  ? '200dma rising'
                  : '200dma falling'}
            </span>
          </div>

          <div className="stat">
            <span className="stat__label">Breadth above 200dma</span>
            <span className={`stat__value ${toneClass(r.breadth_verdict)}`}>
              {pctRaw(r.breadth_pct)}
            </span>
            <span className="stat__note">of the gated universe</span>
          </div>

          <div className="stat">
            <span className="stat__label">India VIX</span>
            <span
              className={`stat__value ${
                r.vix_verdict === 'extreme' ? 'stat__value--loss' : ''
              }`}
            >
              {r.vix === null ? 'n/a' : num(r.vix)}
            </span>
            <span className="stat__note">
              {r.vix_status === 'unavailable'
                ? 'no feed in the pipeline database'
                : `${pct(r.vix_pctile, 0)} of the trailing 252 sessions` +
                  (r.vix_verdict === 'extreme' ? ', gates risk on off' : '')}
            </span>
          </div>
        </div>
      </section>

      {r.reason && <div className="regime__reason">{r.reason}</div>}

      {r.benchmark_is_proxy && r.benchmark_caveat && (
        <div className="banner banner--warn">
          <strong>Benchmark {r.benchmark} is an ETF proxy.</strong>{' '}
          {r.benchmark_caveat}
        </div>
      )}
    </>
  )
}

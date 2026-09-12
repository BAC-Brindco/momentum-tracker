import type { Regime } from '../lib/api'
import { REGIME_LABEL, dateLabel, num, pct, pctRaw } from '../lib/format'
import { CountValue, Kpi, type Tone } from './Kpi'
import { IconBars, IconGauge, IconPulse, IconTrend } from './Icons'

// Green / amber / red by state. The colour is the point: the risk multiplier below
// it is the number that actually changes position sizes, and in risk_off it is 0.0,
// so the strip has to explain why every size on the page reads zero.
//
// It also has to explain WHY the state is what it is. A bare "Neutral" does not
// distinguish "trend and breadth are actively contradicting each other" from "both
// are middling" -- and those are different markets that happen to produce the same
// halved book. So the per-leg verdicts and the `mixed` flag are surfaced next to the
// raw numbers they came from, along with the policy that combined them (which is
// selectable and unvalidated, hence named on screen rather than hidden in config).
//
// Rendered as a KPI-card row (inspiration B): the lead card carries the regime call
// itself, the other three carry the two inputs plus VIX. Tone on each card comes
// from that leg's own verdict where one exists (trend_verdict / breadth_verdict),
// not from a guessed numeric threshold re-derived here -- the backend already did
// that classification and the frontend must not disagree with it.

const VERDICT_LABEL: Record<string, string> = {
  risk_on: 'risk on',
  neutral: 'neutral',
  risk_off: 'risk off',
}

const TONE_FOR_STATE: Record<string, Tone> = {
  risk_on: 'good',
  neutral: 'warn',
  risk_off: 'bad',
  unknown: 'neutral',
}

const TONE_FOR_VERDICT: Record<string, Tone> = {
  risk_on: 'good',
  neutral: 'warn',
  risk_off: 'bad',
}

// VIX colour, by the percentile band the BACKEND assigned (regime.verdict_vix). Not
// re-derived here: `extreme` is s.vix_extreme_pctile, the same threshold that gates
// risk_on off, so a cut-off invented in the browser could colour this card
// differently from the rule that actually moved position sizes.
//
// THREE BANDS, AND THE BOTTOM ONE IS GREY, NOT GREEN
// A depressed VIX is not a calm market -- it is the condition under which a gap
// happens without warning. Green would read as "size up", which regime.py explicitly
// refuses to infer: only the high tail feeds the risk decision. So the low band is
// unremarkable rather than reassuring, and there is no green on this card at all.
//
// `muted` is for no reading, which must not look like a measured, unremarkable one.
const TONE_FOR_VIX: Record<string, Tone> = {
  normal: 'neutral',
  elevated: 'warn',
  extreme: 'bad',
}

const VIX_BAND_LABEL: Record<string, string> = {
  normal: 'normal range',
  elevated: 'elevated',
  extreme: 'extreme',
}

export default function RegimeStrip({ r }: { r: Regime }) {
  const stateTone = TONE_FOR_STATE[r.state] ?? 'neutral'
  const vixTone: Tone = r.vix_verdict ? TONE_FOR_VIX[r.vix_verdict] ?? 'neutral' : 'muted'
  const bands = r.vix_bands

  return (
    <>
      <section className="kpi-row" aria-label="Market regime">
        <Kpi
          lead
          tone={stateTone}
          icon={<IconPulse />}
          label="Regime"
          value={
            <>
              {REGIME_LABEL[r.state] ?? r.state}
              <span className="kpi__mult">&times;{num(r.risk_multiplier, 2)}</span>
            </>
          }
          sub={
            <>
              {r.mixed && (
                <span
                  className="regime__mixed"
                  title="Trend and breadth disagree — the state is a compromise, not a consensus"
                >
                  mixed inputs
                </span>
              )}
              <span
                className="regime__policy"
                title={`Combination policy: ${r.policy}. Options: ${(r.policy_options || []).join(', ')}. Unresolved — to be settled by a regime backtest, not by preference.`}
              >
                policy: {r.policy}
              </span>
              {r.as_of ? `as of ${dateLabel(r.as_of)}` : 'no scan'}
            </>
          }
        />

        <Kpi
          tone={TONE_FOR_VERDICT[r.trend_verdict ?? ''] ?? 'neutral'}
          icon={<IconTrend />}
          label={`${r.benchmark} vs 200DMA`}
          value={pct(r.index_vs_200dma, 2, true)}
          badge={r.benchmark_is_proxy ? 'ETF proxy' : undefined}
          badgeTitle={r.benchmark_caveat ?? undefined}
          sub={
            (r.index_rising === null
              ? '200DMA slope unknown'
              : r.index_rising
                ? '200DMA rising'
                : '200DMA falling') +
            (r.trend_verdict ? ` · leg reads ${VERDICT_LABEL[r.trend_verdict]}` : '')
          }
        />

        <Kpi
          tone={TONE_FOR_VERDICT[r.breadth_verdict ?? ''] ?? 'neutral'}
          icon={<IconBars />}
          label="Breadth > 200DMA"
          // The one figure this card exists to deliver, so it is the one that counts
          // up. The other three cards state theirs plainly.
          value={<CountValue value={r.breadth_pct} format={(n) => pctRaw(n)} />}
          sub={
            'of the gated universe' +
            (r.breadth_verdict ? ` · leg reads ${VERDICT_LABEL[r.breadth_verdict]}` : '')
          }
        />

        <Kpi
          tone={vixTone}
          icon={<IconGauge />}
          label="India VIX"
          value={r.vix === null ? 'n/a' : num(r.vix)}
          badge={r.vix_verdict ? VIX_BAND_LABEL[r.vix_verdict] : undefined}
          badgeTitle={
            bands
              ? `Coloured by the trailing 252-day percentile, not the level. ` +
                `Amber from the ${pct(bands.elevated, 0)}th percentile, red from the ` +
                `${pct(bands.extreme, 0)}th — which is the same threshold that gates ` +
                `risk_on off and can force risk_off. The low band is grey rather than ` +
                `green on purpose: a depressed VIX is not a calm market, and only the ` +
                `high tail feeds the risk decision.`
              : undefined
          }
          sub={
            r.vix_status === 'unavailable'
              ? 'no feed in the pipeline DB'
              : `${pct(r.vix_pctile, 0)} of 252d` +
                (r.vix_verdict === 'extreme' ? ' · gates risk_on off' : '')
          }
        />
      </section>

      {r.reason && <div className="regime__reason">{r.reason}</div>}

      {/* Stated, not corrected for: correcting would need the index level we do not
          have. Disappears automatically once BENCHMARK_IS_PROXY is false. */}
      {r.benchmark_is_proxy && r.benchmark_caveat && (
        <div className="regime__caveat">
          <strong>benchmark: {r.benchmark} &middot; ETF proxy</strong> {r.benchmark_caveat}
        </div>
      )}
    </>
  )
}

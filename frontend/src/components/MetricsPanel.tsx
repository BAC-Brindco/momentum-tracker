import type { Snapshot } from '../lib/api'
import { BREACH_LABEL, crore, inr, num, pct, pctile, shares, asArray } from '../lib/format'

// The numbers beside the chart. Every one of these came from the API; nothing here
// is recomputed, so the panel and the chart cannot disagree.

export default function MetricsPanel({ s }: { s: Snapshot }) {
  return (
    <aside className="metrics-panel">
      <Block title="Momentum">
        <Row label="RS percentile" value={pctile(s.rs_pctile)} strong
             note={s.rs_pctile === null ? 'not in the latest scan' : undefined} />
        <Row label="RS score" value={num(s.rs_score)} />
        <Row label="126d return (skip 5)" value={pct(s.ret_126d_skip5, 1, true)} />
        <Row label="Realized vol 126d" value={pct(s.realized_vol_126d, 2)} />
        <Row label="Dist to 52w high" value={pct(s.dist_52w_high, 2, true)} strong />
        <Row label="52w high" value={inr(s.high52, 2)} />
      </Block>

      <Block title="Sector">
        <Row label="Sector" value={s.sector ?? 'unmapped'}
             note={s.sector === null ? 'not in the classification file' : undefined} />
        <Row label="Sector rank" value={s.sector_rank === null ? '—' : `#${s.sector_rank}`}
             note={s.sector_rank === null ? 'sector below the minimum member count' : undefined} />
      </Block>

      <Block title="Trade quality">
        <Row label="ADV (20d)" value={crore(s.adv)} />
        <Row label="ATR(14)" value={inr(s.atr, 2)} />
        <Row label="ATR as % of price" value={pct(s.atr_pct_of_price, 2)} />
        <Row label="Extension above SMA20" value={s.extension_atr === null ? '—' : `${num(s.extension_atr, 2)} ATR`}
             warn={s.conviction.flags.extended}
             note={s.conviction.flags.extended ? 'extended — conviction docked' : undefined} />
        <Row label="Volume vs 20d median" value={s.vol_vs_median === null ? '—' : `${num(s.vol_vs_median, 2)}×`} />
        <Row label="RSI(14) / RSI(2)" value={`${num(s.rsi14, 1)} / ${num(s.rsi2, 1)}`} />
        <Row label="ADX(14)" value={num(s.adx14, 1)} />
        <Row label="Chandelier (3 ATR)" value={inr(s.chandelier, 2)} />
      </Block>

      <Block title="Regime">
        <Row label="State" value={String(s.regime.state ?? 'unknown')} strong />
        <Row label="Risk multiplier" value={`×${num(s.regime.risk_multiplier ?? 0, 2)}`} />
        {s.regime.breadth_pct !== undefined && s.regime.breadth_pct !== null && (
          <Row label="Breadth" value={`${num(s.regime.breadth_pct, 1)}%`} />
        )}
        {s.regime.note && <Row label="Note" value={s.regime.note} />}
      </Block>

      <Block
        title="Sizing"
        badge={s.sizing.hypothetical ? 'hypothetical' : undefined}
        badgeTitle={
          s.sizing.hypothetical
            ? 'No timing trigger fired today. Shown on a 2×ATR stop so the geometry is visible.'
            : undefined
        }
      >
        <Row label="Entry (next open)" value={inr(s.sizing.entry_ref, 2)} strong />
        <Row label="Stop" value={inr(s.sizing.stop, 2)} loss />
        <Row label="1R" value={inr(s.sizing.one_r, 2)} />
        <Row label="Shares" value={shares(s.sizing.shares)} strong />
        <Row label="Position value" value={inr(s.sizing.position_value)} />
        <Row label="% of book" value={pct(s.sizing.pct_book, 2)} />
        <Row label="Risk amount" value={inr(s.sizing.risk_amount)} />
        {asArray<string>(s.sizing.breach_flags, 'breach_flags').length > 0 && (
          <Row
            label="Flags"
            value={asArray<string>(s.sizing.breach_flags, 'breach_flags').map((f) => BREACH_LABEL[f] ?? f).join(', ')}
            warn
          />
        )}
      </Block>

      <Block title={`Conviction ${s.conviction.score.toFixed(1)} / 10`}>
        {Object.entries(s.conviction.components).map(([k, v]) => (
          <Row
            key={k}
            label={k.replace(/_/g, ' ')}
            value={v > 0 ? `+${num(v, 2)}` : num(v, 2)}
            muted={v === 0}
            note={k === 'pead' && v === 0 ? 'no earnings feed in the DB' : undefined}
          />
        ))}
      </Block>

      <Block title="Signals">
        {s.signals_detail.map((d) => (
          <div key={d.name} className={`sig${d.fired ? ' sig--fired' : ''}`}>
            <div className="sig__head">
              <span className="sig__label">{d.label}</span>
              <span className={`sig__badge${d.timing ? '' : ' sig__badge--context'}`}>
                {d.timing ? 'timing' : 'context'}
              </span>
              <span className={`sig__state${d.fired ? ' sig__state--yes' : ''}`}>
                {d.fired ? 'FIRED' : 'no'}
              </span>
            </div>
            <div className="sig__meta">
              {d.fired
                ? metaLine(d.meta)
                : `reason: ${String(d.meta?.reason ?? 'not met')}`}
            </div>
          </div>
        ))}
      </Block>

      {s.earnings === null && (
        <div className="panel-note">
          Earnings dates unavailable: the pipeline DB carries AGM/EGM (meeting dates),
          not results dates, so no PEAD flag is computed.
        </div>
      )}
    </aside>
  )
}

function metaLine(meta: Record<string, unknown>): string {
  const skip = new Set(['label', 'execution', 'atr_mult'])
  return Object.entries(meta)
    .filter(([k]) => !skip.has(k))
    .map(([k, v]) => `${k.replace(/_/g, ' ')} ${fmt(v)}`)
    .join(' · ')
}

function fmt(v: unknown): string {
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(3)
  if (Array.isArray(v)) return v.join('/')
  return String(v)
}

function Block({
  title,
  children,
  badge,
  badgeTitle,
}: {
  title: string
  children: React.ReactNode
  badge?: string
  badgeTitle?: string
}) {
  return (
    <section className="mblock">
      <h3 className="mblock__title">
        {title}
        {badge && (
          <span className="mblock__badge" title={badgeTitle}>
            {badge}
          </span>
        )}
      </h3>
      <div className="mblock__body">{children}</div>
    </section>
  )
}

function Row({
  label,
  value,
  strong = false,
  loss = false,
  warn = false,
  muted = false,
  note,
}: {
  label: string
  value: string
  strong?: boolean
  loss?: boolean
  warn?: boolean
  muted?: boolean
  note?: string
}) {
  const cls = [
    'mrow__value',
    strong ? 'strong' : '',
    loss ? 'loss' : '',
    warn ? 'warn' : '',
    muted ? 'muted' : '',
  ]
    .filter(Boolean)
    .join(' ')
  return (
    <div className="mrow">
      <div className="mrow__label">{label}</div>
      <div className={cls}>{value}</div>
      {note && <div className="mrow__note">{note}</div>}
    </div>
  )
}

import { useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  type Buildup,
  type OptionChain,
  type OptionDailyRow,
  type OptionExpiry,
  type OptionStrikeRow,
  type PriceLine,
  type StopVsMove,
} from '../lib/api'
import { dateLabel, inr, num, pct, pctile, shares } from '../lib/format'
import { Kpi, type Tone } from './Kpi'

// THE OPTION CHAIN of one underlying, live from Kite, in the manner of Sensibull's
// chain and Vtrender's OI pages -- but read for a MOMENTUM trade, which is why the
// first card is the stop against the option market's own sigma.
//
// Everything numeric is the server's (momentum/options.py); this component only
// chooses what to show. Polls every 15 s while NSE is open and every 60 s after
// the close, when nothing moves and the chain is the closing state.
//
// OI IS IN CONTRACTS HERE. The API carries units (shares), as Kite and NSE do;
// dividing by the lot is a display choice because a desk reads "12,400 contracts at
// the 1,350 call", not "6.2 million shares".

export const BUILDUP_TONE: Record<Buildup, Tone> = {
  long_buildup: 'good',
  short_buildup: 'bad',
  short_covering: 'warn',
  long_unwinding: 'muted',
  flat: 'neutral',
}

const BUILDUP_SHORT: Record<Buildup, string> = {
  long_buildup: 'Long build-up',
  short_buildup: 'Short build-up',
  short_covering: 'Short covering',
  long_unwinding: 'Long unwinding',
  flat: 'Flat',
}

export function buildupTag(b: Buildup | null | undefined, label?: string | null) {
  if (!b) return <span className="tag tag--context">no OI read</span>
  return <span className={`tag tag--bu tag--bu-${b}`}>{label ?? BUILDUP_SHORT[b]}</span>
}

/** The chart lines the chain contributes: put wall below, call wall above, max pain. */
export function wallLines(e: OptionExpiry | undefined, colors: Record<string, string>): PriceLine[] {
  if (!e) return []
  const out: PriceLine[] = []
  if (e.put_wall && colors.oi_put_wall)
    out.push({ price: e.put_wall, title: 'Put wall', color: colors.oi_put_wall, lineStyle: 2 })
  if (e.call_wall && colors.oi_call_wall)
    out.push({ price: e.call_wall, title: 'Call wall', color: colors.oi_call_wall, lineStyle: 2 })
  if (e.max_pain && colors.max_pain)
    out.push({ price: e.max_pain, title: 'Max pain', color: colors.max_pain, lineStyle: 2 })
  return out
}

function contracts(units: number | null, lot: number | null): string {
  if (units === null || !lot) return '—'
  return shares(units / lot)
}

function signedContracts(units: number | null, lot: number | null): string {
  if (units === null || !lot) return '—'
  const c = Math.round(units / lot)
  if (c === 0) return '0'
  return `${c > 0 ? '+' : '−'}${shares(Math.abs(c))}`
}

function vol(v: number | null | undefined): string {
  return v === null || v === undefined ? '—' : `${(v * 100).toFixed(1)}`
}

export default function OptionsPanel({
  name,
  stop,
  stored,
  onLines,
  colors,
  compact = false,
}: {
  name: string
  stop?: StopVsMove | null
  stored?: OptionDailyRow | null
  /** Called with the near expiry's OI levels whenever the chain arrives. */
  onLines?: (lines: PriceLine[]) => void
  colors?: Record<string, string>
  compact?: boolean
}) {
  const [c, setC] = useState<OptionChain | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [which, setWhich] = useState(0)
  const [all, setAll] = useState(false)
  const timer = useRef<number | null>(null)

  useEffect(() => {
    let alive = true
    const once = async () => {
      let next = 60_000
      try {
        const d = await api.optionsChain(name)
        if (!alive) return
        setC(d)
        setErr(null)
        next = d.market === 'open' ? 15_000 : 60_000
      } catch (e) {
        if (!alive) return
        const m = (e as { status?: number; message?: string })
        setErr(m.status === 404 ? 'no listed options' : m.message ?? String(e))
      }
      if (alive) timer.current = window.setTimeout(once, next)
    }
    void once()
    return () => {
      alive = false
      if (timer.current) window.clearTimeout(timer.current)
    }
  }, [name])

  useEffect(() => {
    if (c && onLines && colors) onLines(wallLines(c.expiries[0], colors))
    // onLines is a setter from the parent; re-running on its identity would loop.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [c, colors])

  const e = c?.expiries[Math.min(which, (c?.expiries.length ?? 1) - 1)]
  const rows = useMemo(() => {
    if (!e) return []
    if (all || !e.atm_strike) return e.strikes
    const i = e.strikes.findIndex((r) => r.strike === e.atm_strike)
    const span = 8
    return e.strikes.slice(Math.max(0, i - span), i + span + 1)
  }, [e, all])
  const maxOi = useMemo(
    () => Math.max(1, ...rows.map((r) => Math.max(r.ce.oi ?? 0, r.pe.oi ?? 0))),
    [rows],
  )

  if (err === 'no listed options') {
    return (
      <section className="panel opt">
        <div className="panel__head"><h2>Options</h2></div>
        <p className="panel-note">{name} has no listed NSE options, so there is no implied vol,
          expected move or open-interest read for it.</p>
      </section>
    )
  }
  if (err && !c) {
    return (
      <section className="panel opt">
        <div className="panel__head"><h2>Options</h2></div>
        <p className="panel-note">Live chain unavailable: {err}. The Kite login for today may not
          have run.</p>
      </section>
    )
  }
  if (!c || !e) {
    return (
      <section className="panel opt">
        <div className="panel__head"><h2>Options</h2></div>
        <p className="panel-note">Fetching the chain from Kite…</p>
      </section>
    )
  }

  const lot = c.lot
  const spot = c.spot.ltp
  const near = c.expiries[0]
  const pctileText = stored?.iv_pctile !== null && stored?.iv_pctile !== undefined
    ? `${pctile(stored.iv_pctile)}th pctile of ${stored.iv_hist_n} sessions`
    : stored?.iv_hist_n
      ? `${stored.iv_hist_n} sessions stored; percentile from 20`
      : 'no history yet'
  const stopTone: Tone = !stop ? 'muted' : stop.inside_daily_noise ? 'bad' : stop.inside_expiry_move ? 'warn' : 'good'
  const eventTone: Tone = c.term.event_flag ? 'warn' : 'neutral'
  const painVsSpot = e.max_pain && spot ? e.max_pain / spot - 1 : null

  return (
    <section className="panel opt">
      <header className="panel__head">
        <h2>Options</h2>
        <span className="panel__sub">
          {c.kind} · lot {lot ?? '—'} · spot {inr(spot, 2)}{' '}
          <span className={c.spot.chg_pct !== null && c.spot.chg_pct < 0 ? 'opt__loss' : 'opt__gain'}>
            {pct(c.spot.chg_pct, 2, true)}
          </span>{' '}
          · {c.market === 'open' ? 'live' : 'closing state'} · {c.quoted}/{c.requested} quoted ·{' '}
          {c.prev_session ? `OI change vs ${dateLabel(c.prev_session)}` : 'no prior session stored, so no OI change yet'}
        </span>
      </header>

      <div className="opt__kpis">
        <Kpi
          label={`ATM IV · ${dateLabel(near.expiry)}`}
          value={near.atm_iv === null ? '—' : `${(near.atm_iv * 100).toFixed(1)}%`}
          sub={near.iv_quality === 'thin' ? 'thin chain: call/put IV disagree' : pctileText}
          tone={near.iv_quality === 'thin' ? 'muted' : 'neutral'}
        />
        <Kpi
          label={`Expected move to ${dateLabel(near.expiry)}`}
          value={near.move_pct === null ? '—' : `±${(near.move_pct * 100).toFixed(1)}%`}
          sub={
            near.straddle !== null && spot
              ? `straddle ${inr(near.straddle, 1)} (${pct(near.straddle_pct, 1)}) · 1-day σ ${pct(near.move_1d_pct, 2)}`
              : `1-day σ ${pct(near.move_1d_pct, 2)}`
          }
        />
        {stop && (
          <Kpi
            label="Stop, in one-day sigmas"
            value={stop.stop_in_daily_sigmas === null ? '—' : `${num(stop.stop_in_daily_sigmas, 1)}σ`}
            sub={
              stop.inside_daily_noise
                ? `${pct(stop.stop_pct, 1)} stop is inside one day's priced move`
                : stop.inside_expiry_move
                  ? `${pct(stop.stop_pct, 1)} stop, ${num(stop.stop_in_expiry_sigmas, 2)}σ of the move to expiry`
                  : `${pct(stop.stop_pct, 1)} stop clears the priced move to expiry`
            }
            tone={stopTone}
          />
        )}
        <Kpi
          label="25δ skew (put − call)"
          value={e.rr25 === null ? '—' : `${e.rr25 > 0 ? '+' : ''}${(e.rr25 * 100).toFixed(1)} pts`}
          sub={e.rr25 === null ? 'wings not quoted' : e.rr25 > 0.02 ? 'puts bid: hedging demand' : e.rr25 < -0.01 ? 'calls bid over puts' : 'flat smile'}
          tone={e.rr25 !== null && e.rr25 > 0.03 ? 'warn' : 'neutral'}
        />
        <Kpi
          label="Put/call OI"
          value={e.pcr_oi === null ? '—' : num(e.pcr_oi, 2)}
          sub={`${contracts(e.put_oi, lot)} puts · ${contracts(e.call_oi, lot)} calls · vol PCR ${num(e.pcr_vol, 2)}`}
        />
        <Kpi
          label="Max pain"
          value={e.max_pain === null ? '—' : inr(e.max_pain, 0)}
          sub={painVsSpot === null ? '' : `${pct(painVsSpot, 1, true)} from spot · walls ${inr(e.put_wall, 0)} / ${inr(e.call_wall, 0)}`}
        />
        <Kpi
          label="Futures OI build-up"
          value={c.buildup ? BUILDUP_SHORT[c.buildup] : '—'}
          sub={
            c.fut_oi_chg_pct === null
              ? `${contracts(c.fut_oi_total, lot)} contracts, no prior session to compare`
              : `OI ${pct(c.fut_oi_chg_pct, 1, true)} · price ${pct(c.fut_px_chg_pct, 2, true)} · ${contracts(c.fut_oi_total, lot)} contracts`
          }
          tone={c.buildup ? BUILDUP_TONE[c.buildup] : 'muted'}
        />
        <Kpi
          label="Term structure"
          value={
            c.term.iv_near !== null && c.term.iv_next !== null
              ? `${vol(c.term.iv_near)} → ${vol(c.term.iv_next)}`
              : '—'
          }
          sub={
            !c.term.sound
              ? 'next month too thin to read'
              : c.term.event_flag
                ? `event priced: ±${pct(c.term.event_move_pct, 1)} ${c.term.event_window === 'near' ? 'before' : 'after'} ${dateLabel(near.expiry)}`
                : c.term.event_move_pct
                  ? `${pct(c.term.event_move_pct, 1)} residual jump, below the flag`
                  : 'no event priced'
          }
          tone={eventTone}
        />
      </div>

      <div className="opt__tabs">
        <div className="range" role="tablist" aria-label="Expiry">
          {c.expiries.map((x, i) => (
            <button
              key={x.expiry}
              role="tab"
              aria-selected={i === which}
              className={`range__btn${i === which ? ' range__btn--on' : ''}`}
              onClick={() => setWhich(i)}
            >
              {dateLabel(x.expiry)} · {x.dte}d
            </button>
          ))}
        </div>
        <span className="panel__sub">
          F {inr(e.forward, 2)} ({e.forward_source}) · ATM {inr(e.atm_strike, 0)} · IV solved on {e.n_iv} of{' '}
          {2 * e.n_strikes} legs · {e.iv_quality === 'ok' ? `call/put gap ${vol(e.iv_gap)} pts` : 'thin'}
        </span>
        {!compact && (
          <button type="button" className="chip" onClick={() => setAll((v) => !v)}>
            {all ? 'Around the money' : `All ${e.n_strikes} strikes`}
          </button>
        )}
      </div>

      <div className="table-wrap">
        <table className="chain">
          <thead>
            <tr>
              <th className="num" title="Call open interest, contracts; the bar is relative to the largest OI shown">OI</th>
              <th className="num" title="Change vs the last stored session, contracts">Δ OI</th>
              <th className="num" title="Implied vol, Black-76 on the forward">IV</th>
              <th className="num" title="Delta">δ</th>
              <th className="num">Call</th>
              <th className="chain__strike">Strike</th>
              <th className="num">Put</th>
              <th className="num" title="Delta">δ</th>
              <th className="num" title="Implied vol, Black-76 on the forward">IV</th>
              <th className="num" title="Change vs the last stored session, contracts">Δ OI</th>
              <th className="num" title="Put open interest, contracts">OI</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r: OptionStrikeRow) => {
              const isAtm = r.strike === e.atm_strike
              const marks = [
                r.strike === e.max_pain ? 'max pain' : null,
                r.strike === e.call_wall ? 'call wall' : null,
                r.strike === e.put_wall ? 'put wall' : null,
              ].filter(Boolean)
              const itmCall = spot !== null && r.strike < spot
              return (
                <tr key={r.strike} className={`${isAtm ? 'chain__atm' : ''}${marks.length ? ' chain__marked' : ''}`}>
                  <td className="num chain__oi chain__oi--call">
                    <span className="chain__bar chain__bar--call" style={{ width: `${(100 * (r.ce.oi ?? 0)) / maxOi}%` }} aria-hidden />
                    <span className="chain__oitext">{contracts(r.ce.oi, lot)}</span>
                  </td>
                  <td className={`num ${(r.ce.oi_chg ?? 0) > 0 ? 'opt__gain' : (r.ce.oi_chg ?? 0) < 0 ? 'opt__loss' : 'muted'}`}>{signedContracts(r.ce.oi_chg, lot)}</td>
                  <td className={`num${r.ce.iv === null ? ' muted' : ''}`}>{vol(r.ce.iv)}</td>
                  <td className="num muted">{r.ce.delta === null ? '—' : num(r.ce.delta, 2)}</td>
                  <td className={`num${itmCall ? ' chain__itm' : ''}${!r.ce.fresh ? ' muted' : ''}`} title={r.ce.fresh ? undefined : 'no book and no trade today: stale print'}>{r.ce.ltp === null ? '—' : num(r.ce.ltp, 2)}</td>
                  <td className="chain__strike">
                    {num(r.strike, 0)}
                    {marks.length > 0 && <span className="chain__mark">{marks.join(' · ')}</span>}
                  </td>
                  <td className={`num${!itmCall && spot !== null && r.strike > spot ? ' chain__itm' : ''}${!r.pe.fresh ? ' muted' : ''}`} title={r.pe.fresh ? undefined : 'no book and no trade today: stale print'}>{r.pe.ltp === null ? '—' : num(r.pe.ltp, 2)}</td>
                  <td className="num muted">{r.pe.delta === null ? '—' : num(r.pe.delta, 2)}</td>
                  <td className={`num${r.pe.iv === null ? ' muted' : ''}`}>{vol(r.pe.iv)}</td>
                  <td className={`num ${(r.pe.oi_chg ?? 0) > 0 ? 'opt__gain' : (r.pe.oi_chg ?? 0) < 0 ? 'opt__loss' : 'muted'}`}>{signedContracts(r.pe.oi_chg, lot)}</td>
                  <td className="num chain__oi chain__oi--put">
                    <span className="chain__bar chain__bar--put" style={{ width: `${(100 * (r.pe.oi ?? 0)) / maxOi}%` }} aria-hidden />
                    <span className="chain__oitext">{contracts(r.pe.oi, lot)}</span>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <div className="table-foot opt__note">
        IV is Black-76 on the forward ({e.forward_source === 'future' ? 'the matching future' : e.forward_source === 'parity' ? 'put-call parity, no future for this expiry' : 'spot carried forward'}),
        solved by bisection on the book mid or today&apos;s last trade; a strike with neither is shown greyed and gets no IV.
        Expected move is F × σ × √T. The event read splits near and next total variance into a flat rate plus one jump.
        {c.store_error && ' Stored history unavailable, so no OI change or percentile this view.'}
      </div>
    </section>
  )
}

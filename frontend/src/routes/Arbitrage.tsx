import { useEffect, useMemo, useRef, useState } from 'react'
import { api, type ArbBoard, type ArbCalendar, type ArbCarry } from '../lib/api'
import { ErrorBox, Loading } from '../components/States'
import { num, pct } from '../lib/format'

// ARBITRAGE — cash & carry and calendar spreads over every NSE future, live from Kite.
//
// The server holds ONE quote sweep for 10s and re-does only the arithmetic when the
// hurdle or costs change (momentum/arbitrage.py). So the inputs here are cheap to
// change, and the poll rate follows the market: 5s while NSE is open, 60s after the close,
// when the numbers are last-traded and nothing moves.
//
// RANKING IS ON EXECUTABLE PRICES. A row whose book is empty falls back to last
// prices and is tagged "LTP", because a last-price basis is a number you cannot trade.

type Tab = 'carry' | 'reverse' | 'calendar'
type Seg = 'all' | 'stock' | 'index'

const STEP = 40

function sp(v: number | null | undefined, d = 2): string {
  return pct(v, d, true)
}

function edgeCls(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return 'num muted'
  return v > 0 ? 'num arb__pos' : 'num'
}

export default function Arbitrage() {
  // Inputs in display units (% and bp); the API takes fractions.
  const [hurdlePct, setHurdlePct] = useState<number | null>(null)
  const [ccBp, setCcBp] = useState<number | null>(null)
  const [calBp, setCalBp] = useState<number | null>(null)
  const [tab, setTab] = useState<Tab>('carry')
  const [seg, setSeg] = useState<Seg>('all')
  const [execOnly, setExecOnly] = useState(false)
  const [minOi, setMinOi] = useState(0)
  const [q, setQ] = useState('')
  const [shown, setShown] = useState(STEP)

  const [data, setData] = useState<ArbBoard | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const timer = useRef<number | null>(null)

  const params = useMemo(
    () => ({
      hurdle: hurdlePct === null ? undefined : hurdlePct / 100,
      cost_cc: ccBp === null ? undefined : ccBp / 1e4,
      cost_cal: calBp === null ? undefined : calBp / 1e4,
    }),
    [hurdlePct, ccBp, calBp],
  )

  useEffect(() => {
    let alive = true
    const once = async () => {
      let next = 60_000
      try {
        const d = await api.arbitrage(params)
        if (!alive) return
        setData(d)
        setError(null)
        // First load: seed the inputs from the server's defaults.
        setHurdlePct((h) => (h === null ? +(d.defaults.hurdle * 100).toFixed(2) : h))
        setCcBp((c) => (c === null ? +(d.defaults.cost_cc * 1e4).toFixed(1) : c))
        setCalBp((c) => (c === null ? +(d.defaults.cost_cal * 1e4).toFixed(1) : c))
        next = d.market === 'open' ? 5_000 : 60_000
      } catch (e) {
        if (!alive) return
        setError(e instanceof Error ? e : new Error(String(e)))
      }
      if (alive) timer.current = window.setTimeout(once, next)
    }
    // Debounce typing in the inputs.
    timer.current = window.setTimeout(once, data ? 350 : 0)
    return () => {
      alive = false
      if (timer.current) window.clearTimeout(timer.current)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params])

  useEffect(() => setShown(STEP), [tab, seg, execOnly, minOi, q])

  const filt = <T extends { name: string; kind: string; executable: boolean }>(xs: T[], oi: (x: T) => number | null) =>
    xs.filter(
      (x) =>
        (seg === 'all' || x.kind === seg) &&
        (!execOnly || x.executable) &&
        (minOi <= 0 || (oi(x) ?? 0) >= minOi) &&
        (!q || x.name.startsWith(q.toUpperCase())),
    )

  const carry = useMemo(() => {
    if (!data) return []
    const xs = filt(data.carry, (x) => x.oi_contracts)
    const k = tab === 'reverse' ? 'edge_rev' : 'edge_long'
    // While the market is open, tradeable rows outrank last-price ones: an LTP edge is
    // a number nobody can fill. After the close every book is empty, so edge alone.
    const live = data.market === 'open'
    return [...xs].sort(
      (a, b) =>
        (live ? Number(b.executable) - Number(a.executable) : 0) ||
        (b[k] ?? -Infinity) - (a[k] ?? -Infinity),
    )
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, tab, seg, execOnly, minOi, q])

  const cals = useMemo(() => {
    if (!data) return []
    const xs = filt(data.calendar, (x) => x.far_oi_contracts)
    const best = (c: ArbCalendar) => Math.max(c.edge_short ?? -Infinity, c.edge_long ?? -Infinity)
    const live = data.market === 'open'
    return [...xs].sort(
      (a, b) => (live ? Number(b.executable) - Number(a.executable) : 0) || best(b) - best(a),
    )
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, seg, execOnly, minOi, q])

  if (!data && error) {
    return (
      <section className="panel">
        <header className="panel__head">
          <h2>Arbitrage</h2>
        </header>
        <ErrorBox error={error} />
        <p className="muted arb__note">
          The scanner needs today's Kite session. The morning Kite login runs on weekdays, so
          over the weekend and before about 07:45 IST there is no token.
        </p>
      </section>
    )
  }
  if (!data) return <Loading what="futures quotes" />

  const s = data.summary
  return (
    <div className="arb">
      <header className="panel__head mkt__pagehead">
        <h2>Arbitrage</h2>
        <span className="panel__sub">
          Cash &amp; carry and calendar spreads · {s.underlyings} underlyings, {s.futures} futures ·
          Kite {data.market === 'open' ? 'live' : 'last traded (market closed)'} · as of{' '}
          {data.as_of.slice(11, 19)} IST
          {error && <> · <span className="mkt__chg--down">refresh failed: {error.message}</span></>}
        </span>
      </header>

      <div className="kpi-row arb__kpis">
        <Stat label="Median stock carry (near, ann.)" value={pct(s.median_stock_carry_ann, 2)}
          sub={`vs hurdle ${pct(data.params.hurdle, 2)}`} />
        <Stat label="Carry above hurdle" value={String(s.carry_above_hurdle)} sub="long stock, short future" />
        <Stat label="Reverse carry" value={String(s.reverse_opportunities)} sub="sell stock, long future" />
        <Stat label="Calendar rich / cheap" value={`${s.calendar_rich} / ${s.calendar_cheap}`} sub="far leg vs hurdle" />
        <Stat label="Executable books" value={pct(s.executable_share, 0)}
          sub={data.market === 'open' ? 'both legs quoted' : 'books empty after close'} />
      </div>

      <div className="fscreen__filters arb__controls">
        <label className="arb__field">
          Hurdle %
          <input type="number" step="0.25" min="0" max="50" value={hurdlePct ?? ''}
            onChange={(e) => setHurdlePct(e.target.value === '' ? 0 : +e.target.value)} />
        </label>
        <label className="arb__field" title={costTitle(data.defaults.cost_cc_breakdown)}>
          C&amp;C cost bp
          <input type="number" step="1" min="0" max="500" value={ccBp ?? ''}
            onChange={(e) => setCcBp(e.target.value === '' ? 0 : +e.target.value)} />
        </label>
        <label className="arb__field" title={costTitle(data.defaults.cost_cal_breakdown)}>
          Calendar cost bp
          <input type="number" step="1" min="0" max="500" value={calBp ?? ''}
            onChange={(e) => setCalBp(e.target.value === '' ? 0 : +e.target.value)} />
        </label>
        <select value={seg} onChange={(e) => setSeg(e.target.value as Seg)} aria-label="Segment">
          <option value="all">Stocks + indices</option>
          <option value="stock">Stocks</option>
          <option value="index">Indices</option>
        </select>
        <label className="arb__field">
          Min OI (contracts)
          <input type="number" step="100" min="0" value={minOi}
            onChange={(e) => setMinOi(+e.target.value || 0)} />
        </label>
        <label className="fscreen__check">
          <input type="checkbox" checked={execOnly} onChange={(e) => setExecOnly(e.target.checked)} />
          Executable only
        </label>
        <input className="fscreen__search" placeholder="Symbol…" value={q}
          onChange={(e) => setQ(e.target.value)} aria-label="Filter by symbol" />
      </div>

      <section className="panel">
        <header className="panel__head">
          <h2>Index term structure</h2>
          <span className="panel__sub">basis to spot, points and annualised, per expiry</span>
        </header>
        <div className="table-wrap">
          <table className="dtable">
            <thead>
              <tr>
                <th>Index</th>
                <th className="num">Spot</th>
                {[0, 1, 2].map((i) => (
                  <th key={i} className="num">{['Near', 'Next', 'Far'][i]}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.indices.map((ix) => (
                <tr key={ix.name}>
                  <td>{ix.name}</td>
                  <td className="num">{num(ix.spot, 2)}</td>
                  {[0, 1, 2].map((i) => {
                    const c = ix.curve[i]
                    return (
                      <td key={i} className="num">
                        {c ? (
                          <>
                            {sp(c.basis_ann)}{' '}
                            <span className="muted">
                              ({c.basis_pts !== null && c.basis_pts > 0 ? '+' : ''}{num(c.basis_pts, 1)} · {c.days}d)
                            </span>
                          </>
                        ) : '—'}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel">
        <header className="panel__head">
          <h2>Term-structure map</h2>
          <span className="panel__sub">
            each dot is a stock: near-month carry (x) against the near→next forward carry (y).
            On the diagonal the curve is flat. Above it the far leg is rich (sell the calendar),
            below it cheap. Ticked names clear the hurdle after costs.
          </span>
        </header>
        <TermMap cals={cals.filter((c) => c.kind === 'stock' && c.near_days > 0)} hurdle={data.params.hurdle} />
      </section>

      <section className="panel">
        <header className="panel__head arb__tabs" role="tablist">
          {(
            [
              ['carry', `Cash & carry (${s.carry_above_hurdle})`],
              ['reverse', `Reverse (${s.reverse_opportunities})`],
              ['calendar', `Calendar (${s.calendar_rich + s.calendar_cheap})`],
            ] as [Tab, string][]
          ).map(([k, label]) => (
            <button key={k} type="button" role="tab" aria-selected={tab === k}
              className={`btn btn--sm${tab === k ? '' : ' btn--ghost'}`} onClick={() => setTab(k)}>
              {label}
            </button>
          ))}
          <span className="panel__sub">
            {tab === 'calendar'
              ? 'sorted by best edge either way · edge = net annualised minus hurdle'
              : 'sorted by edge vs hurdle · ann. on calendar days to expiry'}
          </span>
        </header>
        {tab === 'calendar' ? (
          <CalendarTable rows={cals.slice(0, shown)} />
        ) : (
          <CarryTable rows={carry.slice(0, shown)} reverse={tab === 'reverse'} />
        )}
        {shown < (tab === 'calendar' ? cals.length : carry.length) && (
          <button type="button" className="btn fscreen__more" onClick={() => setShown(shown + STEP * 3)}>
            Show more ({(tab === 'calendar' ? cals.length : carry.length) - shown} left)
          </button>
        )}
      </section>

      <p className="muted arb__note">
        Executable = crossing both best quotes now (spot ask / future bid for carry). "LTP" rows
        have an empty book and use last prices, so they rank but are not tradeable as shown.
        Stock futures settle physically, so a carry held to expiry pays delivery STT on the
        stock sale (already in the C&amp;C cost). Dividends are not modelled: an ex-date
        before expiry makes the basis look thin, but the carry holder receives it. F&amp;O ban
        status is not checked. Quotes: {data.quoted}/{data.requested} keys in {data.fetch_ms} ms.
      </p>
    </div>
  )
}

/** Contract value in lakh: a lot is ₹1–30 L, which crore rounds to 0.1. */
function lakh(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `₹ ${(v / 1e5).toFixed(1)} L`
}

function costTitle(b: Record<string, number>): string {
  return Object.entries(b)
    .map(([k, v]) => `${k.replace(/_/g, ' ')}: ${(v * 1e4).toFixed(2)} bp`)
    .join('\n')
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="kpi kpi--neutral">
      <div className="kpi__label">{label}</div>
      <div className="kpi__value">{value}</div>
      {sub && <div className="kpi__sub">{sub}</div>}
    </div>
  )
}

function Liq({ bp }: { bp: number | null }) {
  return <>{bp === null ? '—' : num(bp, 1)}</>
}

function CarryTable({ rows, reverse }: { rows: ArbCarry[]; reverse: boolean }) {
  return (
    <div className="table-wrap">
      <table className="dtable arb__table">
        <thead>
          <tr>
            <th>Symbol</th>
            <th>Expiry</th>
            <th className="num">Days</th>
            <th className="num">Spot</th>
            <th className="num">Future</th>
            <th className="num">Basis</th>
            <th className="num">Basis ann.</th>
            <th className="num">{reverse ? 'Exec (S bid / F ask)' : 'Exec (S ask / F bid)'}</th>
            <th className="num">Net ann.</th>
            <th className="num">Edge</th>
            <th className="num" title="Stock's near carry vs the cross-section, robust z">RV z</th>
            <th className="num">Lot value</th>
            <th className="num">OI</th>
            <th className="num">Vol</th>
            <th className="num" title="Future / spot bid-ask, bp">Spread bp</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => {
            const ex = reverse ? c.exec_rev_pct : c.exec_long_pct
            const net = reverse ? c.net_rev_ann : c.net_long_ann
            const edge = reverse ? c.edge_rev : c.edge_long
            return (
              <tr key={c.tradingsymbol}>
                <td>
                  {c.name}
                  {c.kind === 'index' && <span className="tag tag--context">index</span>}
                  {!c.executable && <span className="tag tag--thin" title="Empty book: last prices">LTP</span>}
                  {c.expiry_today && <span className="tag tag--warn">expiry</span>}
                </td>
                <td className="muted">{c.expiry.slice(5)}</td>
                <td className="num">{c.days}</td>
                <td className="num">{num(c.spot, 2)}</td>
                <td className="num">{num(c.fut, 2)}</td>
                <td className="num">{sp(c.basis_pct, 2)}</td>
                <td className="num">{sp(c.basis_ann, 2)}</td>
                <td className="num">{sp(ex, 2)}</td>
                <td className="num">{sp(net, 2)}</td>
                <td className={edgeCls(edge)}>{sp(edge, 2)}</td>
                <td className="num">{c.rv_z === null ? '—' : `${c.rv_z > 0 ? '+' : ''}${num(c.rv_z, 1)}`}</td>
                <td className="num">{lakh(c.contract_value)}</td>
                <td className="num">{c.oi_contracts?.toLocaleString('en-IN') ?? '—'}</td>
                <td className="num">{c.volume_contracts?.toLocaleString('en-IN') ?? '—'}</td>
                <td className="num">
                  <Liq bp={c.fut_spread_bp} /> / <Liq bp={c.spot_spread_bp} />
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function CalendarTable({ rows }: { rows: ArbCalendar[] }) {
  return (
    <div className="table-wrap">
      <table className="dtable arb__table">
        <thead>
          <tr>
            <th>Symbol</th>
            <th>Pair</th>
            <th className="num">Gap d</th>
            <th className="num">Near</th>
            <th className="num">Far</th>
            <th className="num">Spread</th>
            <th className="num">Fwd ann.</th>
            <th className="num">Near carry ann.</th>
            <th className="num" title="Forward carry minus near carry">Kink</th>
            <th className="num" title="Sell far, buy near: net annualised minus hurdle">Edge: sell cal.</th>
            <th className="num" title="Buy far, sell near: net annualised plus hurdle">Edge: buy cal.</th>
            <th className="num">Far OI</th>
            <th className="num" title="Near / far bid-ask, bp">Spread bp</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.near + c.far}>
              <td>
                {c.name}
                {c.kind === 'index' && <span className="tag tag--context">index</span>}
                {!c.executable && <span className="tag tag--thin" title="Empty book: last prices">LTP</span>}
              </td>
              <td className="muted">
                {c.near_expiry.slice(5)} → {c.far_expiry.slice(5)}
              </td>
              <td className="num">{c.gap_days}</td>
              <td className="num">{num(c.near_px, 2)}</td>
              <td className="num">{num(c.far_px, 2)}</td>
              <td className="num">
                {c.spread_pts !== null && c.spread_pts > 0 ? '+' : ''}
                {num(c.spread_pts, 2)} <span className="muted">({sp(c.spread_pct, 2)})</span>
              </td>
              <td className="num">{sp(c.fwd_ann, 2)}</td>
              <td className="num">{sp(c.near_carry_ann, 2)}</td>
              <td className="num">{sp(c.kink, 2)}</td>
              <td className={edgeCls(c.edge_short)}>{sp(c.edge_short, 2)}</td>
              <td className={edgeCls(c.edge_long)}>{sp(c.edge_long, 2)}</td>
              <td className="num">{c.far_oi_contracts?.toLocaleString('en-IN') ?? '—'}</td>
              <td className="num">
                <Liq bp={c.near_spread_bp} /> / <Liq bp={c.far_spread_bp} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Near carry (x) vs forward carry (y), one dot per stock's near/next pair. The axes
 * share one scale, so the diagonal y = x is a flat curve. Dots that clear the hurdle
 * either way are filled with the gain colour and labelled; the rest stay neutral ink.
 * Colour is never the only carrier: those dots also get a label and a ring. */
function TermMap({ cals, hurdle }: { cals: ArbCalendar[]; hurdle: number }) {
  const W = 720
  const H = 320
  const P = 44
  const pts = cals
    .filter((c) => c.near_carry_ann !== null && c.fwd_ann !== null && c.gap_days > 7)
    .map((c) => ({
      c,
      x: c.near_carry_ann as number,
      y: c.fwd_ann as number,
      hit: (c.edge_short ?? -1) > 0 || (c.edge_long ?? -1) > 0,
    }))
  if (pts.length < 3) return <div className="muted arb__note">Not enough quoted pairs to map.</div>
  // Clip to the 2nd–98th percentile so one broken quote cannot flatten the cloud.
  const all = pts.flatMap((p) => [p.x, p.y]).sort((a, b) => a - b)
  const qt = (f: number) => all[Math.min(all.length - 1, Math.max(0, Math.floor(f * all.length)))]
  let lo = Math.min(qt(0.02), 0, hurdle)
  let hi = Math.max(qt(0.98), hurdle)
  const pad = (hi - lo) * 0.06
  lo -= pad
  hi += pad
  const sx = (v: number) => P + ((Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * (W - P * 2)
  const sy = (v: number) => H - P + -((Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * (H - P * 2)
  const ticks = niceTicks(lo, hi)
  const labelled = pts
    .filter((p) => p.hit)
    .sort((a, b) => Math.abs(b.y - b.x) - Math.abs(a.y - a.x))
    .slice(0, 8)
  return (
    <svg className="arbmap" viewBox={`0 0 ${W} ${H}`} role="img"
      aria-label="Near-month carry against forward carry per stock">
      {ticks.map((t) => (
        <g key={t}>
          <line x1={P} x2={W - P} y1={sy(t)} y2={sy(t)} className="arbmap__grid" />
          <line y1={P} y2={H - P} x1={sx(t)} x2={sx(t)} className="arbmap__grid" />
          <text x={P - 6} y={sy(t) + 4} textAnchor="end" className="arbmap__label">{pct(t, 0)}</text>
          <text x={sx(t)} y={H - P + 16} textAnchor="middle" className="arbmap__label">{pct(t, 0)}</text>
        </g>
      ))}
      <line x1={sx(lo)} y1={sy(lo)} x2={sx(hi)} y2={sy(hi)} className="arbmap__diag" />
      <line x1={P} x2={W - P} y1={sy(hurdle)} y2={sy(hurdle)} className="arbmap__hurdle" />
      <text x={W - P} y={sy(hurdle) - 5} textAnchor="end" className="arbmap__label">
        hurdle {pct(hurdle, 1)}
      </text>
      <text x={W / 2} y={H - 6} textAnchor="middle" className="arbmap__label">near-month carry, annualised</text>
      <text x={12} y={H / 2} textAnchor="middle" transform={`rotate(-90 12 ${H / 2})`} className="arbmap__label">
        forward carry near→next
      </text>
      {pts.map((p) => (
        <circle key={p.c.near} cx={sx(p.x)} cy={sy(p.y)} r={p.hit ? 5 : 4}
          className={p.hit ? 'arbmap__dot arbmap__dot--hit' : 'arbmap__dot'}>
          <title>
            {`${p.c.name}  near ${pct(p.x, 2)}  fwd ${pct(p.y, 2)}  kink ${sp(p.c.kink, 2)}\n` +
              `sell cal. edge ${sp(p.c.edge_short, 2)} · buy cal. edge ${sp(p.c.edge_long, 2)}`}
          </title>
        </circle>
      ))}
      {labelled.map((p) => (
        <text key={`l${p.c.near}`} x={sx(p.x) + 7} y={sy(p.y) - 6} className="arbmap__name">
          {p.c.name}
        </text>
      ))}
    </svg>
  )
}

function niceTicks(lo: number, hi: number): number[] {
  const span = hi - lo
  const raw = span / 5
  const mag = Math.pow(10, Math.floor(Math.log10(raw)))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= 6) ?? raw
  const out: number[] = []
  for (let t = Math.ceil(lo / step) * step; t <= hi + 1e-12; t += step) out.push(+t.toFixed(6))
  return out
}

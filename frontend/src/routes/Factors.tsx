import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, ApiError, type FactorMeta, type FactorUniverse } from '../lib/api'
import { ErrorBox, Loading } from '../components/States'
import { crore, dateLabel } from '../lib/format'
import { FactorTrack, GROUP_TITLES, SCALE, rawLine, sigma } from '../components/factorUi'

// THE FACTOR SCREEN: the whole gated universe ranked by any one factor.
//
// RANKED BY THE RAW VALUE WHERE THERE IS ONE. Exposures are clipped at ±3σ, and at
// the tails they tie -- on 2026-10-22 eight names sat at exactly +3.04σ on long-term
// reversal. The raw descriptor (the 5y−1y return, the beta, the market cap) still
// orders them, so a factor with a single raw input sorts by it and shows σ beside it.
// Composites (Value, Quality, ...) have no single raw number and sort by σ.
//
// OPENS ON LONG-TERM REVERSAL, because nothing else in the app shows it across names.
// The note under the picker says what it does and does not mean.

interface Row {
  i: number
  isin: string
  symbol: string
  sector: string | null
  peer: string | null
  mcap: number | null
  rank: number | null
}

const TAILS = 15
const TABLE_STEP = 60
const COLS = ['beta', 'momentum', 'lt_reversal', 'size', 'value', 'quality'] as const

const NOTES: Record<string, string> = {
  lt_reversal:
    'The return from five years ago to one year ago. The reversal effect in the literature ' +
    'is that long-run LOSERS tend to beat long-run winners over the next few years, so the ' +
    'top of this list is where reversal predicts weakness, not strength. Not backtested on ' +
    'this data: a description of the book, not a signal. Blank for names with under five ' +
    'years of prices.',
  momentum:
    'Twelve-month return skipping the latest month. The shortlist selects on a related 126-day ' +
    'measure, so shortlisted names cluster at the top.',
}

export default function Factors() {
  const [params, setParams] = useSearchParams()
  const key = params.get('f') || 'lt_reversal'
  const [u, setU] = useState<FactorUniverse | null>(null)
  const [err, setErr] = useState<{ status?: number; message: string } | null>(null)
  const [sector, setSector] = useState('')
  const [onlyList, setOnlyList] = useState(false)
  const [q, setQ] = useState('')
  const [sort, setSort] = useState<{ col: string; desc: boolean }>({ col: key, desc: true })
  const [shown, setShown] = useState(TABLE_STEP)

  const load = useCallback(async () => {
    setErr(null)
    try {
      setU(await api.factors())
    } catch (e) {
      const ae = e as ApiError
      setErr({ status: ae.status, message: ae.message ?? String(e) })
    }
  }, [])
  useEffect(() => void load(), [load])
  useEffect(() => {
    setSort({ col: key, desc: true })
    setShown(TABLE_STEP)
  }, [key])

  const meta = useMemo(() => new Map((u?.factors ?? []).map((f) => [f.key, f])), [u])
  const factor: FactorMeta | undefined = meta.get(key)

  const rows: Row[] = useMemo(() => {
    if (!u || !u.isin) return []
    return u.isin.map((isin, i) => ({
      i,
      isin,
      symbol: u.symbol![i],
      sector: u.sector![i],
      peer: u.peer_group![i],
      mcap: u.mcap_cr![i],
      rank: u.shortlist_rank![i],
    }))
  }, [u])

  const zOf = useCallback((k: string, i: number) => u?.z?.[k]?.[i] ?? null, [u])
  const rawRec = useCallback(
    (i: number) => {
      const r: Record<string, number | null> = {}
      for (const [k, arr] of Object.entries(u?.raw ?? {})) r[k] = arr[i]
      return r
    },
    [u],
  )
  /** The value a factor ranks by: its raw descriptor if it has one, else σ. */
  const rankVal = useCallback(
    (k: string, i: number) => {
      const rk = meta.get(k)?.raw_key
      const v = rk ? (rk === 'mcap_cr' ? u?.mcap_cr?.[i] : u?.raw?.[rk]?.[i]) : zOf(k, i)
      return v === undefined ? null : v
    },
    [meta, u, zOf],
  )

  const sectors = useMemo(
    () => Array.from(new Set(rows.map((r) => r.sector).filter(Boolean) as string[])).sort(),
    [rows],
  )
  const filtered = useMemo(() => {
    const qq = q.trim().toUpperCase()
    return rows.filter(
      (r) =>
        (!sector || r.sector === sector) &&
        (!onlyList || r.rank !== null) &&
        (!qq || r.symbol.includes(qq)),
    )
  }, [rows, sector, onlyList, q])

  const ranked = useMemo(
    () =>
      filtered
        .filter((r) => rankVal(key, r.i) !== null)
        .sort((a, b) => (rankVal(key, b.i) as number) - (rankVal(key, a.i) as number)),
    [filtered, key, rankVal],
  )

  const table = useMemo(() => {
    const val = (r: Row): number | string | null =>
      sort.col === 'symbol' ? r.symbol : sort.col === 'mcap' ? r.mcap : rankVal(sort.col, r.i)
    return [...filtered].sort((a, b) => {
      const va = val(a)
      const vb = val(b)
      if (va === null && vb === null) return 0
      if (va === null) return 1
      if (vb === null) return -1
      const c = typeof va === 'string' ? va.localeCompare(vb as string) : (va as number) - (vb as number)
      return sort.desc ? -c : c
    })
  }, [filtered, sort, rankVal])

  if (err) return <ErrorBox error={err} onRetry={() => void load()} />
  if (!u) return <Loading what="the factor screen" />
  if (!u.available) {
    return (
      <div className="state state--empty">
        <div className="state__title">No factor run yet</div>
        <p>Exposures are computed after the daily scan (cli.py factors).</p>
      </div>
    )
  }

  const pick = (k: string) => setParams(k === 'lt_reversal' ? {} : { f: k })
  const head = (col: string, label: string, cls = 'num') => (
    <th
      className={`${cls} sortable${sort.col === col ? ' sortable--on' : ''}`}
      onClick={() => setSort((s) => ({ col, desc: s.col === col ? !s.desc : col !== 'symbol' }))}
      aria-sort={sort.col === col ? (sort.desc ? 'descending' : 'ascending') : 'none'}
    >
      {label}
      {sort.col === col ? (sort.desc ? ' ↓' : ' ↑') : ''}
    </th>
  )

  return (
    <div className="page fscreen">
      <header className="snap-head">
        <div className="snap-head__left">
          <h2 className="snap-head__title">Factor screen</h2>
          <div className="snap-head__sub">
            {u.n} names in the gated universe, z-scores vs the cap-weighted {u.market} market,{' '}
            {dateLabel(u.as_of)}
            {u.fundamentals_as_of ? ` · fundamentals ${dateLabel(u.fundamentals_as_of)}` : ''}
          </div>
        </div>
      </header>

      <section className="panel fpick" aria-label="Choose a factor">
        {(['style', 'fundamental', 'idio'] as const).map((g) => (
          <div key={g} className="ctl__row">
            <span className="ctl__label">{GROUP_TITLES[g]}</span>
            {u.factors
              .filter((f) => f.group === g)
              .map((f) => (
                <button
                  key={f.key}
                  type="button"
                  className={`chip${f.key === key ? ' chip--on' : ''}`}
                  onClick={() => pick(f.key)}
                  title={f.definition}
                >
                  {f.label}
                </button>
              ))}
          </div>
        ))}
        {factor && (
          <p className="fpick__note">
            <strong>{factor.label}.</strong> {factor.definition}.{' '}
            {NOTES[key] ?? ''}
            {!factor.raw_key && ' Ranked by σ: a composite has no single raw number.'}
          </p>
        )}
      </section>

      <div className="fscreen__filters">
        <select value={sector} onChange={(e) => setSector(e.target.value)} aria-label="Sector">
          <option value="">All sectors</option>
          {sectors.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
        <label className="fscreen__check">
          <input type="checkbox" checked={onlyList} onChange={(e) => setOnlyList(e.target.checked)} />
          Shortlist only
        </label>
        <input
          className="fscreen__search"
          placeholder="Symbol…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="Filter by symbol"
        />
        <span className="muted">
          {filtered.length} shown, {ranked.length} with a {factor?.label ?? key} value
        </span>
      </div>

      <section className="panel">
        <header className="panel__head">
          <h2>Distribution</h2>
          <span className="panel__sub">
            {factor?.label} across the {filtered.length} names shown · ticks below the axis are
            today's shortlist
          </span>
        </header>
        <Histogram
          values={filtered.map((r) => zOf(key, r.i))}
          marks={filtered.filter((r) => r.rank !== null).map((r) => ({ v: zOf(key, r.i), label: r.symbol }))}
        />
      </section>

      <div className="ftails">
        {[
          { title: `Highest ${factor?.label ?? ''}`, list: ranked.slice(0, TAILS) },
          { title: `Lowest ${factor?.label ?? ''}`, list: ranked.slice(-TAILS).reverse() },
        ].map((side) => (
          <section className="panel" key={side.title}>
            <header className="panel__head">
              <h2>{side.title}</h2>
            </header>
            <div role="table" aria-label={side.title}>
              {side.list.map((r) => {
                const line = rawLine(key, rawRec(r.i))
                return (
                  <Link key={r.isin} to={`/snapshot/${r.isin}`} className="ftail" role="row">
                    <span className="ftail__sym" role="cell">
                      {r.symbol}
                      {r.rank !== null && <span className="tag tag--context">#{r.rank}</span>}
                    </span>
                    <span className="ftail__sector muted" role="cell">{r.peer ?? r.sector ?? '—'}</span>
                    <span role="cell"><FactorTrack v={zOf(key, r.i)} /></span>
                    <span role="cell" className="frow__value">{sigma(zOf(key, r.i))}</span>
                    <span role="cell" className="frow__value frow__value--muted">{line ?? ''}</span>
                  </Link>
                )
              })}
            </div>
          </section>
        ))}
      </div>

      <section className="panel">
        <header className="panel__head">
          <h2>All names</h2>
          <span className="panel__sub">click a heading to sort · σ vs market</span>
        </header>
        <div className="table-wrap">
          <table className="dtable fscreen__table">
            <thead>
              <tr>
                {head('symbol', 'Symbol', '')}
                <th>Sector</th>
                {head('mcap', 'Mcap')}
                {head(key, factor?.label ?? key)}
                <th className="num">{factor?.raw_key ? 'Input' : ''}</th>
                {COLS.filter((c) => c !== key).map((c) => (
                  <th key={c} className="num sortable" onClick={() => setSort({ col: c, desc: true })}>
                    {meta.get(c)?.label ?? c}
                    {sort.col === c ? (sort.desc ? ' ↓' : ' ↑') : ''}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.slice(0, shown).map((r) => (
                <tr key={r.isin}>
                  <td>
                    <Link to={`/snapshot/${r.isin}`}>{r.symbol}</Link>
                    {r.rank !== null && <span className="tag tag--context">#{r.rank}</span>}
                  </td>
                  <td className="muted">{r.sector ?? '—'}</td>
                  <td className="num">{crore(r.mcap === null ? null : r.mcap * 1e7)}</td>
                  <td className="num fscreen__key">{sigma(zOf(key, r.i))}</td>
                  <td className="num muted">{factor?.raw_key ? rawLine(key, rawRec(r.i)) : ''}</td>
                  {COLS.filter((c) => c !== key).map((c) => (
                    <td key={c} className="num">{sigma(zOf(c, r.i), 1)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {shown < table.length && (
          <button type="button" className="btn fscreen__more" onClick={() => setShown(shown + TABLE_STEP * 4)}>
            Show more ({table.length - shown} left)
          </button>
        )}
      </section>
    </div>
  )
}

/** Count of names per quarter-sigma bin on the fixed ±3σ axis, shortlist ticked below. */
function Histogram({
  values,
  marks,
}: {
  values: (number | null)[]
  marks: { v: number | null; label: string }[]
}) {
  const W = 720
  const H = 120
  const AX = 22
  const PAD = 24     // room for the ±3σ labels, which centre on the plot's edges
  const BIN = 0.25
  const nb = (2 * SCALE) / BIN
  const counts = new Array(nb).fill(0)
  for (const v of values) {
    if (v === null || !Number.isFinite(v)) continue
    const b = Math.min(nb - 1, Math.max(0, Math.floor((v + SCALE) / BIN)))
    counts[b] += 1
  }
  const max = Math.max(1, ...counts)
  const xOf = (v: number) => ((Math.max(-SCALE, Math.min(SCALE, v)) + SCALE) / (2 * SCALE)) * W
  const bw = W / nb
  return (
    <svg className="fhist" viewBox={`${-PAD} 0 ${W + 2 * PAD} ${H + AX + 14}`} role="img" aria-label="Distribution of exposures">
      {counts.map((c, b) => {
        const h = (c / max) * H
        return (
          <rect key={b} x={b * bw + 1} y={H - h} width={bw - 2} height={h} className="fhist__bar">
            <title>{`${(b * BIN - SCALE).toFixed(2)}σ to ${(b * BIN - SCALE + BIN).toFixed(2)}σ: ${c} names`}</title>
          </rect>
        )
      })}
      <line x1="0" x2={W} y1={H} y2={H} className="fhist__axis" />
      {[-3, -2, -1, 0, 1, 2, 3].map((g) => (
        <g key={g}>
          <line x1={xOf(g)} x2={xOf(g)} y1={H} y2={H + 4} className="fhist__axis" />
          <text x={xOf(g)} y={H + AX + 10} textAnchor="middle" className="fhist__label">
            {g > 0 ? `+${g}σ` : g < 0 ? `−${-g}σ` : '0'}
          </text>
        </g>
      ))}
      {marks
        .filter((m) => m.v !== null && Number.isFinite(m.v))
        .map((m) => (
          <line key={m.label} x1={xOf(m.v as number)} x2={xOf(m.v as number)} y1={H + 6} y2={H + 16} className="fhist__mark">
            <title>{`${m.label} ${sigma(m.v)}`}</title>
          </line>
        ))}
    </svg>
  )
}

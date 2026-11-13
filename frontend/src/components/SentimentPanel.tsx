import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type NewsBoard, type OptionsBoard, type Regime } from '../lib/api'
import { dateLabel, num, pct } from '../lib/format'
import { Kpi, type Tone } from './Kpi'

// SENTIMENT: what the option market, the vol index and the news flow say about how
// crowded the mood is, in one place under the Options read.
//
// NOT A SCORE. Every input below is shown with its own number and the band it falls
// in; the one-line read at the top counts which way the bands lean (fear or
// confidence) and says so in words. The bands are round numbers from desk practice,
// not fitted: a put/call OI ratio above 1.2 is "put-heavy" because that is where
// Indian desks start calling the index hedged, not because 1.2 was optimised. Nothing
// here changes position sizes; the regime strip above does that.
//
// All inputs are endpoints the dashboard already calls: the stored options sweep, the
// regime (India VIX and its percentile), and the shortlist news board.

type Lean = 'fear' | 'confidence' | 'balanced' | null

interface Row {
  key: string
  label: string
  value: string
  band: string
  lean: Lean
  tone: Tone
  note?: string
}

function leanTone(l: Lean): Tone {
  if (l === 'fear') return 'bad'
  if (l === 'confidence') return 'warn'
  if (l === 'balanced') return 'neutral'
  return 'muted'
}

export default function SentimentPanel() {
  const [b, setB] = useState<OptionsBoard | null>(null)
  const [r, setR] = useState<Regime | null>(null)
  const [n, setN] = useState<NewsBoard | null>(null)
  const [done, setDone] = useState(false)

  useEffect(() => {
    Promise.allSettled([api.optionsBoard(), api.regime(), api.newsBoard()]).then(([ob, rg, nb]) => {
      if (ob.status === 'fulfilled') setB(ob.value)
      if (rg.status === 'fulfilled') setR(rg.value)
      if (nb.status === 'fulfilled') setN(nb.value)
      setDone(true)
    })
  }, [])

  if (!done) return null
  const nifty = b?.available ? b.indices.find((x) => x.name === 'NIFTY') : undefined
  const rows: Row[] = []

  // 1. Index put/call OI, near expiry.
  if (nifty?.near_pcr_oi !== null && nifty?.near_pcr_oi !== undefined) {
    const v = nifty.near_pcr_oi
    const lean: Lean = v > 1.2 ? 'fear' : v < 0.7 ? 'confidence' : 'balanced'
    rows.push({
      key: 'pcr', label: `NIFTY put/call OI · ${dateLabel(nifty.near_expiry)}`, value: num(v, 2),
      band: v > 1.2 ? 'put-heavy: the index book is hedged' : v < 0.7 ? 'call-heavy: calls chased, little protection' : 'balanced',
      lean, tone: leanTone(lean),
    })
  } else {
    rows.push({ key: 'pcr', label: 'NIFTY put/call OI', value: '—', band: 'no stored index chain', lean: null, tone: 'muted' })
  }

  // 2. Index 25-delta skew.
  if (nifty?.near_rr25 !== null && nifty?.near_rr25 !== undefined) {
    const pts = 100 * nifty.near_rr25
    const lean: Lean = pts > 3 ? 'fear' : pts < -1 ? 'confidence' : 'balanced'
    rows.push({
      key: 'skew', label: 'NIFTY 25δ skew (put − call)', value: `${pts > 0 ? '+' : ''}${pts.toFixed(1)} pts`,
      band: pts > 3 ? 'puts bid: hedging demand' : pts < -1 ? 'calls bid over puts: upside chased' : 'flat smile',
      lean, tone: leanTone(lean),
    })
  }

  // 3. India VIX and its percentile, classified by the backend.
  if (r && r.vix !== null) {
    const lean: Lean = r.vix_verdict === 'extreme' ? 'fear' : r.vix_verdict === 'elevated' ? 'fear' : r.vix_pctile !== null && r.vix_pctile < 0.2 ? 'confidence' : 'balanced'
    rows.push({
      key: 'vix', label: 'India VIX', value: num(r.vix, 2),
      band: r.vix_pctile === null ? 'no percentile'
        : `${Math.round(100 * r.vix_pctile)}th percentile of ${r.vix_bands ? '252 sessions' : 'history'} · ${r.vix_verdict ?? 'normal'}${r.vix_pctile < 0.2 ? ' (a low VIX is not a calm market)' : ''}`,
      lean, tone: leanTone(lean),
    })
  }

  // 4. Stock positioning: how the futures books are being built across F&O names.
  if (b?.available && b.summary) {
    const c = b.summary.buildup_counts
    const dir = c.long_buildup + c.short_buildup
    if (dir > 0) {
      const share = c.long_buildup / dir
      const lean: Lean = share > 0.6 ? 'confidence' : share < 0.4 ? 'fear' : 'balanced'
      rows.push({
        key: 'buildup', label: 'F&O stocks: futures OI build-up', value: `${c.long_buildup} long · ${c.short_buildup} short`,
        band: share > 0.6 ? 'longs being built across the market' : share < 0.4 ? 'shorts being built across the market' : 'mixed',
        lean, tone: leanTone(lean),
        note: `${c.short_covering} short covering · ${c.long_unwinding} long unwinding · ${c.flat} flat`,
      })
    } else {
      rows.push({ key: 'buildup', label: 'F&O stocks: futures OI build-up', value: '—', band: 'needs two stored sessions', lean: null, tone: 'muted' })
    }
    // 5. Where stock IV sits in its own history.
    const pcts = b.rows.map((x) => x.iv_pctile).filter((x): x is number => x !== null).sort((a, z) => a - z)
    if (pcts.length >= 20) {
      const med = pcts[Math.floor(pcts.length / 2)]
      const lean: Lean = med > 0.8 ? 'fear' : med < 0.2 ? 'confidence' : 'balanced'
      rows.push({
        key: 'ivp', label: 'Stock IV percentile, median', value: `${Math.round(100 * med)}th`,
        band: med > 0.8 ? 'vol is expensive across names: the market is paying for movement' : med < 0.2 ? 'vol is cheap across names: movement is not being paid for' : 'ordinary',
        lean, tone: leanTone(lean),
      })
    } else {
      rows.push({ key: 'ivp', label: 'Stock IV percentile, median', value: '—', band: `${b.summary.with_pctile} of ${b.summary.names} names have 20 sessions of history`, lean: null, tone: 'muted' })
    }
    // 6. Events priced on the shortlist.
    const ev = b.rows.filter((x) => x.shortlist_rank !== null && x.shortlist_rank !== undefined && x.event_flag)
    rows.push({
      key: 'events', label: 'Shortlist names with an event priced', value: String(ev.length),
      band: ev.length ? ev.slice(0, 5).map((x) => `${x.name} ±${pct(x.event_move_pct, 1)}`).join(' · ') : 'none: no results-sized jump priced before expiry',
      lean: null, tone: ev.length ? 'warn' : 'neutral',
    })
  }

  // 7. Shortlist news tone, GDELT.
  if (n?.available && n.rows.length) {
    const covered = n.rows.filter((x) => x.sentiment_7d !== null)
    const pos = n.rows.reduce((s, x) => s + x.pos_24h, 0)
    const neg = n.rows.reduce((s, x) => s + x.neg_24h, 0)
    if (covered.length) {
      const mean = covered.reduce((s, x) => s + (x.sentiment_7d ?? 0), 0) / covered.length
      const lean: Lean = mean < -0.2 ? 'fear' : mean > 0.2 ? 'confidence' : 'balanced'
      rows.push({
        key: 'news', label: 'Shortlist news tone, 7 days', value: `${mean > 0 ? '+' : ''}${mean.toFixed(2)}`,
        band: `${covered.length} of ${n.rows.length} names covered · 24h: ${pos} positive, ${neg} negative`,
        lean, tone: leanTone(lean),
      })
    } else {
      rows.push({ key: 'news', label: 'Shortlist news tone', value: '—', band: 'no GDELT coverage of the list this week', lean: null, tone: 'muted' })
    }
  }

  if (rows.every((x) => x.lean === null)) return null

  const fear = rows.filter((x) => x.lean === 'fear').length
  const conf = rows.filter((x) => x.lean === 'confidence').length
  const read = rows.filter((x) => x.lean !== null).length
  const net = conf - fear
  // One word at hero size; the sentence that explains it goes in the sub-line. A
  // phrase at that size wraps word-per-line and reads as a headline gone wrong.
  const [headline, gloss] =
    net >= 2 ? ['Complacent', 'confidence on most inputs: little hedged, movement not paid for']
      : net === 1 ? ['Confident', 'more inputs lean confidence than fear']
      : net === 0 ? ['Balanced', 'the leans cancel, or nothing leans']
      : net === -1 ? ['Cautious', 'more inputs lean fear than confidence']
      : ['Fearful', 'hedged and paying for protection on most inputs']
  const headTone: Tone = net >= 2 ? 'warn' : net <= -2 ? 'bad' : 'neutral'

  return (
    <section className="panel sentiment" id="sentiment">
      <header className="panel__head">
        <h2>Sentiment</h2>
        <div className="panel__sub">
          the option market, the vol index and the news flow, each with its own band · not a
          score and not a scan input · <Link to="/guide#sentiment">how to read it</Link>
        </div>
      </header>
      <div className="opt__kpis sentiment__head">
        <Kpi
          lead
          label="Read"
          value={headline}
          sub={`${gloss} · ${fear} lean fear, ${conf} lean confidence, ${read - fear - conf} balanced, of ${read} inputs with a reading`}
          tone={headTone}
        />
      </div>
      <div className="sentiment__rows" role="table" aria-label="Sentiment inputs">
        {rows.map((x) => (
          <div key={x.key} className={`sentiment__row sentiment__row--${x.tone}`} role="row">
            <span role="cell" className="sentiment__label">{x.label}</span>
            <span role="cell" className="sentiment__value num">{x.value}</span>
            <span role="cell" className="sentiment__band">
              {x.lean && <span className={`tag tag--lean-${x.lean}`}>{x.lean}</span>}
              {x.band}
              {x.note && <span className="muted"> · {x.note}</span>}
            </span>
          </div>
        ))}
      </div>
    </section>
  )
}

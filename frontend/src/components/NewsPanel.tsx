import { useEffect, useMemo, useRef, useState } from 'react'
import {
  createChart,
  HistogramSeries,
  LineSeries,
  CrosshairMode,
  type MouseEventParams,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts'
import { api, type History, type NewsBlock } from '../lib/api'
import { chartPalette } from '../lib/theme'
import { dateLabel, num } from '../lib/format'

// NEWS VOLUME AND SENTIMENT, after Bloomberg's News Publication Count and News
// Positive / Negative Sentiment Count on a stock chart.
//
// Top pane: articles naming the company per bin (bars, left axis) under the close
// (line, right axis). Bottom pane: positive stories up, negative stories down. Below:
// the headlines, newest first, one row per distinct title.
//
// The source is GDELT (momentum/news.py), so two things differ from Bloomberg and are
// said on the panel rather than buried: the tone is the whole ARTICLE's, not the
// company's, and the timestamp is when GDELT processed the story (its 15-minute
// batch), not when the publisher posted it.
//
// Signs, not colour alone: every count and score below is written with + or −, the
// same rule the rest of the app follows for gain and loss.

const IST_OFFSET = 19800 // lightweight-charts draws UTC; shift so the axis reads IST

const MODES = [
  { key: 'intraday', label: '7D · 30 min' },
  { key: 'daily', label: '30D · daily' },
] as const
type Mode = (typeof MODES)[number]['key']

function signed(v: number | null | undefined, dp = 2): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  if (v === 0) return (0).toFixed(dp)
  return `${v > 0 ? '+' : '−'}${Math.abs(v).toFixed(dp)}`
}

function istTime(iso: string): string {
  const d = new Date(iso)
  return d.toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

// 15:30 IST on a session date, as the chart's shifted timestamp.
function closeStamp(day: string): UTCTimestamp {
  const [y, m, d] = day.split('-').map(Number)
  return (Date.UTC(y, m - 1, d, 10, 0) / 1000 + IST_OFFSET) as UTCTimestamp
}

interface Readout { label: string; n: number; pos: number; neg: number; close: number | null }

export default function NewsPanel({ isin, hist }: { isin: string; hist: History }) {
  const [news, setNews] = useState<NewsBlock | null>(null)
  const [failed, setFailed] = useState(false)
  const [mode, setMode] = useState<Mode>('intraday')
  const [readout, setReadout] = useState<Readout | null>(null)
  const [themeTick, setThemeTick] = useState(0)
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    setNews(null)
    setFailed(false)
    api.news(isin).then(setNews).catch(() => setFailed(true))
  }, [isin])

  useEffect(() => {
    const bump = () => setThemeTick((t) => t + 1)
    window.addEventListener('mt:theme', bump)
    return () => window.removeEventListener('mt:theme', bump)
  }, [])

  // The rows the chart draws, in its own time axis for the mode.
  const series = useMemo(() => {
    if (!news?.available || !news.bins || !news.daily) return null
    const closes = new Map(hist.bars.map((b) => [b.time, b.close]))
    if (mode === 'intraday') {
      const t = news.bins.t.map((x) => (x + IST_OFFSET) as UTCTimestamp)
      const first = news.bins.t.length ? news.bins.t[0] : Date.now() / 1000 - 7 * 86400
      const from = new Date(first * 1000).toISOString().slice(0, 10)
      const price = hist.bars
        .filter((b) => b.time >= from)
        .map((b) => ({ time: closeStamp(b.time) as Time, value: b.close }))
      return {
        n: t.map((time, i) => ({ time: time as Time, value: news.bins!.n[i] })),
        pos: t.map((time, i) => ({ time: time as Time, value: news.bins!.pos[i] })),
        neg: t.map((time, i) => ({ time: time as Time, value: -news.bins!.neg[i] })),
        price,
        closes,
      }
    }
    const d = news.daily.d.slice(-30)
    const off = news.daily.d.length - d.length
    const from = d[0] ?? ''
    return {
      n: d.map((time, i) => ({ time: time as Time, value: news.daily!.n[off + i] })),
      pos: d.map((time, i) => ({ time: time as Time, value: news.daily!.pos[off + i] })),
      neg: d.map((time, i) => ({ time: time as Time, value: -news.daily!.neg[off + i] })),
      price: hist.bars.filter((b) => b.time >= from).map((b) => ({ time: b.time as Time, value: b.close })),
      closes,
    }
  }, [news, hist, mode])

  useEffect(() => {
    const el = box.current
    if (!el || !series) return
    const P = chartPalette()
    const chart = createChart(el, {
      width: el.clientWidth,
      height: 340,
      layout: {
        background: { color: P.bg },
        textColor: P.text,
        fontFamily: "'Montserrat', system-ui, sans-serif",
        fontSize: 11,
        panes: { separatorColor: P.border, separatorHoverColor: P.guide, enableResize: false },
      },
      grid: { vertLines: { color: P.grid }, horzLines: { color: P.grid } },
      crosshair: { mode: CrosshairMode.Normal },
      leftPriceScale: { visible: true, borderColor: P.border, scaleMargins: { top: 0.1, bottom: 0 } },
      rightPriceScale: { borderColor: P.border, scaleMargins: { top: 0.1, bottom: 0.1 } },
      timeScale: { borderColor: P.border, timeVisible: mode === 'intraday', secondsVisible: false, rightOffset: 2 },
    })
    const count = chart.addSeries(HistogramSeries, {
      color: P.donch, priceScaleId: 'left', priceFormat: { type: 'volume' }, title: 'Articles',
      priceLineVisible: false, lastValueVisible: false,
    })
    count.setData(series.n)
    const price = chart.addSeries(LineSeries, {
      color: P.text, lineWidth: 1, priceScaleId: 'right', priceLineVisible: false, lastValueVisible: true,
    })
    price.setData(series.price)
    const pos = chart.addSeries(HistogramSeries, {
      color: P.up, priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false,
    }, 1)
    pos.setData(series.pos)
    const neg = chart.addSeries(HistogramSeries, {
      color: P.down, priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false,
    }, 1)
    neg.setData(series.neg)
    const panes = chart.panes()
    if (panes[0]) panes[0].setStretchFactor(2.4)
    if (panes[1]) panes[1].setStretchFactor(1)
    chart.timeScale().fitContent()

    const onMove = (p: MouseEventParams<Time>) => {
      if (!p.time) return setReadout(null)
      const g = (s: typeof count) => (p.seriesData.get(s) as { value?: number } | undefined)?.value ?? 0
      const label = typeof p.time === 'number'
        ? new Date((p.time - IST_OFFSET) * 1000).toLocaleString('en-IN', {
            timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false,
          }) + ' IST'
        : dateLabel(String(p.time))
      const c = (p.seriesData.get(price) as { value?: number } | undefined)?.value ?? null
      setReadout({ label, n: g(count), pos: g(pos), neg: -g(neg), close: c })
    }
    chart.subscribeCrosshairMove(onMove)
    const ro = new ResizeObserver((e) => chart.applyOptions({ width: e[0].contentRect.width }))
    ro.observe(el)
    return () => {
      ro.disconnect()
      chart.unsubscribeCrosshairMove(onMove)
      chart.remove()
    }
  }, [series, mode, themeTick])

  const head = (
    <div className="panel__head">
      <h2>News</h2>
      <span className="panel__sub">
        GDELT articles naming the company · story tone ≥ {signed(news?.thresholds.pos, 1)} positive, ≤{' '}
        {signed(news?.thresholds.neg, 1)} negative
        {news?.status.last_slot && <> · feed through {istTime(news.status.last_slot)} IST</>}
      </span>
    </div>
  )

  if (failed) {
    return (
      <section className="panel news">
        {head}
        <p className="panel-note">News could not be loaded.</p>
      </section>
    )
  }
  if (!news) return null
  if (!news.available) {
    return (
      <section className="panel news">
        {head}
        <p className="panel-note">
          No news ingested yet. The hourly GDELT job fills this; locally it is{' '}
          <code>cli.py news-ingest</code>.
        </p>
      </section>
    )
  }

  const s = news.summary!
  const quiet = (news.daily?.n.reduce((a, b) => a + b, 0) ?? 0) === 0
  return (
    <section className="panel news">
      {head}

      <div className="news__stats">
        <span>
          <b>{s.today}</b> today ({signed(s.today_pos, 0)} / {signed(-s.today_neg, 0)})
        </span>
        <span><b>{s.last_7d}</b> in 7 days</span>
        <span>normal {num(s.baseline_daily, 1)}/day</span>
        <span title="Today's count over the 30-day daily average">
          heat <b>{s.heat === null ? '—' : `${num(s.heat, 1)}×`}</b>
        </span>
        <span title="Mean story label over 7 days: +1 all positive, −1 all negative">
          sentiment 7d <b>{signed(s.sentiment_7d)}</b>
        </span>
        <div className="range news__range">
          {MODES.map((m) => (
            <button
              key={m.key}
              className={`range__btn${mode === m.key ? ' range__btn--on' : ''}`}
              onClick={() => setMode(m.key)}
            >
              {m.label}
            </button>
          ))}
        </div>
      </div>

      {quiet ? (
        <p className="panel-note">
          No article named this company in the last 30 days. GDELT covers the large and
          mid caps well; for most small caps "no news" is the normal state, not missing data.
        </p>
      ) : (
        <>
          <div className="news__legend" aria-live="polite">
            {readout ? (
              <>
                <span>{readout.label}</span>
                <span>articles <b>{readout.n}</b></span>
                <span>positive <b>{signed(readout.pos, 0)}</b></span>
                <span>negative <b>{signed(-readout.neg, 0)}</b></span>
                {readout.close !== null && <span>close <b>{num(readout.close, 2)}</b></span>}
              </>
            ) : (
              <span className="muted">bars: articles (left axis) · line: close · lower pane: + positive / − negative stories</span>
            )}
          </div>
          <div ref={box} className="news__chart" />
        </>
      )}

      {news.headlines && news.headlines.length > 0 && (
        <div className="news__heads" role="table" aria-label="Headlines">
          {news.headlines.map((h) => (
            <div key={h.url} className="news__row" role="row">
              <span role="cell" className={`news__mark news__mark--${h.label > 0 ? 'pos' : h.label < 0 ? 'neg' : 'flat'}`}
                    title={`tone ${signed(h.tone)}`}>
                {h.label > 0 ? '+' : h.label < 0 ? '−' : '·'}
              </span>
              <span role="cell" className="news__time">{istTime(h.seen_at)}</span>
              <a role="cell" className="news__title" href={h.url} target="_blank" rel="noreferrer noopener">
                {h.title}
              </a>
              <span role="cell" className="news__src">{h.source}</span>
            </div>
          ))}
        </div>
      )}
      <p className="panel-note">
        Tone is GDELT's score for the whole article, not for this company: a negative
        story that names it in passing counts as negative here. Times are when GDELT
        processed the story, usually within half an hour of publication.
      </p>
    </section>
  )
}

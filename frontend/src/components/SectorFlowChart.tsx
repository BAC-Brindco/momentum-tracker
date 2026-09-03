import { useEffect, useRef, useState } from 'react'
import {
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  LineSeries,
  LineStyle,
  LineType,
  CrosshairMode,
  type MouseEventParams,
  type SeriesMarker,
  type Time,
} from 'lightweight-charts'
import { api, type SectorHistory } from '../lib/api'
import { num } from '../lib/format'

// Per-sector fortnightly FPI net flow: bars for the sign, a line for the trend.
//
// WHY BOTH, AND WHY IT IS SWITCHABLE
// Forty bars answer "was this fortnight a buy or a sell?" but not "is the run
// improving?" -- the eye cannot integrate a signed bar series. The line answers the
// second question and is the SAME data, not a smoothing, so it adds no assumption.
// Bars-only and line-only are offered because either alone is legitimate: bars for
// reading one period, line for reading the arc.
//
// A NOTE ON THE ZERO LINE
// Every value here is signed and the sign is the whole point, so zero is drawn
// explicitly rather than left for the reader to locate on a moving axis.

const MODES = [
  { key: 'both', label: 'Bar + Line' },
  { key: 'bars', label: 'Bars' },
  { key: 'line', label: 'Line' },
] as const

type Mode = (typeof MODES)[number]['key']

// Dark-theme values (canvas cannot resolve CSS custom properties, so these are
// literal hex kept in step with index.css by hand -- see the note in PriceChart.tsx).
const POS = '#2FBE84'
const NEG = '#FF6259'
const LINE = '#5B8DFF'
const CHART_BG = '#0E141C'
const CHART_TEXT = '#8A96A6'
const CHART_GRID = '#1A212C'
const CHART_BORDER = '#262E3B'
const ZERO_LINE = '#5A6576'

export default function SectorFlowChart({ sector }: { sector: string }) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const [data, setData] = useState<SectorHistory | null>(null)
  const [mode, setMode] = useState<Mode>('both')
  const [hover, setHover] = useState<string>('')
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    api
      .flowHistory(sector)
      .then((d) => alive && setData(d))
      .catch((e) => alive && setErr(String(e?.message ?? e)))
    return () => {
      alive = false
    }
  }, [sector])

  useEffect(() => {
    const el = hostRef.current
    if (!el || !data || !data.available || data.points.length === 0) return

    const chart = createChart(el, {
      width: el.clientWidth,
      height: 300,
      layout: {
        background: { color: CHART_BG },
        textColor: CHART_TEXT,
        fontFamily: "'Montserrat', system-ui, sans-serif",
        fontSize: 11,
      },
      grid: { vertLines: { color: CHART_GRID }, horzLines: { color: CHART_GRID } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: {
        borderColor: CHART_BORDER,
        scaleMargins: { top: 0.12, bottom: 0.12 },
      },
      timeScale: {
        borderColor: CHART_BORDER,
        // Fortnight ends are two weeks apart, so every point gets a label; without
        // this the axis thins them out and the reader cannot tell which fortnight a
        // bar belongs to.
        timeVisible: false,
        fixLeftEdge: true,
        fixRightEdge: true,
      },
      localization: {
        priceFormatter: (v: number) =>
          `${v >= 0 ? '+' : '−'}${Math.abs(v).toLocaleString('en-IN')}`,
      },
    })

    const bars = data.points.map((p) => ({
      time: p.time,
      value: p.value,
      color: p.value >= 0 ? POS : NEG,
    }))

    let priceRef: ReturnType<typeof chart.addSeries> | null = null

    if (mode === 'both' || mode === 'bars') {
      const hist = chart.addSeries(HistogramSeries, {
        priceLineVisible: false,
        lastValueVisible: false,
        base: 0, // signed data: bars must grow from zero, not from the pane floor
      })
      hist.setData(bars as unknown as Parameters<typeof hist.setData>[0])
      priceRef = hist
    }

    if (mode === 'both' || mode === 'line') {
      const line = chart.addSeries(LineSeries, {
        color: LINE,
        lineWidth: 2,
        lineType: LineType.Curved,
        priceLineVisible: false,
        lastValueVisible: false,
        pointMarkersVisible: true,
        pointMarkersRadius: 3,
      })
      line.setData(
        data.points.map((p) => ({ time: p.time, value: p.value })) as unknown as Parameters<
          typeof line.setData
        >[0],
      )
      if (!priceRef) priceRef = line

      // Mark the extremes: on a 60-point series the biggest inflow and outflow are
      // the two points anyone actually looks for.
      const vals = data.points.map((p) => p.value)
      const hi = data.points[vals.indexOf(Math.max(...vals))]
      const lo = data.points[vals.indexOf(Math.min(...vals))]
      const marks: SeriesMarker<Time>[] = []
      if (hi) {
        marks.push({
          time: hi.time as Time,
          position: 'aboveBar',
          shape: 'circle',
          color: POS,
          text: `peak +${num(hi.value, 0)}`,
        })
      }
      if (lo && lo.time !== hi?.time) {
        marks.push({
          time: lo.time as Time,
          position: 'belowBar',
          shape: 'circle',
          color: NEG,
          text: `trough ${num(lo.value, 0)}`,
        })
      }
      marks.sort((a, b) => String(a.time).localeCompare(String(b.time)))
      if (marks.length) createSeriesMarkers<Time>(line, marks)
    }

    if (priceRef) {
      priceRef.createPriceLine({
        price: 0,
        color: ZERO_LINE,
        lineWidth: 1,
        lineStyle: LineStyle.Solid,
        axisLabelVisible: true,
        title: '0',
      })
    }

    const byTime = new Map(data.points.map((p) => [p.time, p]))
    const onMove = (param: MouseEventParams<Time>) => {
      const t = param.time ? String(param.time) : ''
      const p = byTime.get(t)
      if (!p || !param.point) {
        setHover('')
        return
      }
      setHover(
        `${p.label} · net ${p.value >= 0 ? '+' : '−'}₹${num(Math.abs(p.value), 0)} cr`,
      )
    }
    chart.subscribeCrosshairMove(onMove)
    chart.timeScale().fitContent()

    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width
      if (w && w > 0) chart.applyOptions({ width: Math.floor(w) })
    })
    ro.observe(el)

    return () => {
      ro.disconnect()
      chart.unsubscribeCrosshairMove(onMove)
      chart.remove()
    }
  }, [data, mode])

  if (err) {
    return <div className="sfc__msg">Could not load flow history: {err}</div>
  }
  if (!data) return <div className="sfc__msg">Loading {sector} flow history…</div>
  if (!data.available || data.points.length === 0) {
    return <div className="sfc__msg">No stored flow history for {sector}.</div>
  }

  const st = data.stats
  return (
    <div className="sfc">
      <div className="sfc__bar">
        <div className="sfc__stats">
          <Stat label="Periods" value={String(st.periods)} />
          <Stat
            label="Net over window"
            value={`${(st.net_total ?? 0) >= 0 ? '+' : '−'}₹${num(
              Math.abs(st.net_total ?? 0),
              0,
            )} cr`}
            tone={(st.net_total ?? 0) >= 0 ? 'gain' : 'loss'}
          />
          <Stat
            label="Fortnights bought"
            value={`${st.inflow_periods}/${st.periods} (${num(st.pct_periods_positive ?? 0, 0)}%)`}
          />
          <Stat
            label="Best / worst"
            value={`+${num(st.best ?? 0, 0)} / ${num(st.worst ?? 0, 0)}`}
          />
        </div>
        <div className="sfc__mode">
          {MODES.map((m) => (
            <button
              key={m.key}
              className={`chip${mode === m.key ? ' chip--on' : ''}`}
              onClick={() => setMode(m.key)}
            >
              {m.label}
            </button>
          ))}
        </div>
      </div>

      <div className="sfc__hover">
        {hover || (
          <span className="muted">
            Hover a fortnight for its exact net. Green is FPI buying, red selling.
          </span>
        )}
      </div>

      <div ref={hostRef} className="sfc__host" />

      <div className="sfc__foot">
        <strong>{sector}</strong> aggregates {data.components.length} NSDL sector
        {data.components.length === 1 ? '' : 's'}: {data.components.join(', ')}. Each
        bar is their combined net FPI investment for that fortnight — NSDL publishes
        this per half-month period, not daily.
      </div>
    </div>
  )
}

function Stat({
  label,
  value,
  tone,
}: {
  label: string
  value: string
  tone?: 'gain' | 'loss'
}) {
  return (
    <div className="sfc__stat">
      <div className="sfc__statlabel">{label}</div>
      <div className={`sfc__statvalue${tone ? ` ${tone}` : ''}`}>{value}</div>
    </div>
  )
}

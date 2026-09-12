import { useEffect, useMemo, useRef, useState } from 'react'
import {
  createChart,
  createSeriesMarkers,
  CandlestickSeries,
  HistogramSeries,
  LineSeries,
  LineStyle,
  CrosshairMode,
  type ISeriesApi,
  type MouseEventParams,
  type SeriesMarker,
  type Time,
} from 'lightweight-charts'
import type { History } from '../lib/api'
import { num } from '../lib/format'

// Lightweight Charts v5 notes -- the v4 API is NOT compatible:
//   * chart.addSeries(SeriesDefinition, options, paneIndex); addCandlestickSeries() is gone
//   * createSeriesMarkers(series, markers), not series.setMarkers()
//   * panes are the third addSeries argument; pane 0 is price
//   * price lines still come from series.createPriceLine(...)
//
// WHICH INDICATORS EXIST IS THE BACKEND'S CALL, WHICH ARE VISIBLE IS THE USER'S.
// data.series is declared server-side, so adding an indicator there makes it appear
// in the toggle row here with no frontend change, and the two can never disagree
// about which pane something belongs in. Visibility is local component state.
//
// PANES ARE ASSIGNED DYNAMICALLY. Hiding RSI must not leave an empty pane where it
// used to be, so pane indices are allocated in order over the *visible* panes only.

interface Props {
  data: History
  height?: number
}

// Dark-theme chart palette. lightweight-charts renders to <canvas>, which cannot
// resolve CSS custom properties (`var(--x)`) at paint time, so these are literal
// hex values kept in step with the tokens in index.css by hand. Candle up/down and
// the overlay lines are overridden here rather than trusting `data.colors` from the
// API -- those were tuned for a white background and several (the deep navy SMAs in
// particular) would be close to invisible on a near-black one. Green=up / red=down
// is preserved; only the exact hues change.
const CHART_BG = '#0E141C'
const CHART_TEXT = '#8A96A6'
const CHART_GRID = '#1A212C'
const CHART_BORDER = '#262E3B'
const GUIDE = '#3A4353'
const UP = '#2FBE84'
const DOWN = '#FF6259'
const SMA20 = '#5B8DFF'
const SMA100 = '#C792EA'
const SMA200 = '#E8A93B'
const DONCH_HI = '#4FD1C5'
const DONCH_LO = '#FF9466'
const DONCH20_LO = '#7B8698'
const RSI_COLOR = '#5B8DFF'
const ADX_COLOR = '#E8A93B'
const MACD_COLOR = '#5B8DFF'
const MACD_SIGNAL_COLOR = '#E8A93B'

export default function PriceChart({ data, height = 560 }: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [legend, setLegend] = useState<string>('')

  const defaults = useMemo(
    () => new Set(data.series.filter((s) => s.default).map((s) => s.key)),
    [data.series],
  )
  const [on, setOn] = useState<Set<string>>(defaults)
  useEffect(() => setOn(defaults), [defaults])

  const toggle = (key: string) =>
    setOn((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })

  useEffect(() => {
    const el = containerRef.current
    if (!el) return

    const chart = createChart(el, {
      width: el.clientWidth,
      height,
      layout: {
        background: { color: CHART_BG },
        textColor: CHART_TEXT,
        fontFamily: "'Montserrat', system-ui, sans-serif",
        fontSize: 11,
        panes: { separatorColor: CHART_BORDER, separatorHoverColor: '#3A4353', enableResize: true },
      },
      grid: { vertLines: { color: CHART_GRID }, horzLines: { color: CHART_GRID } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: CHART_BORDER, scaleMargins: { top: 0.08, bottom: 0.08 } },
      timeScale: { borderColor: CHART_BORDER, rightOffset: 6, timeVisible: false },
      localization: { priceFormatter: (p: number) => p.toFixed(2) },
    })

    // ---------------------------------------------------------- pane allocation
    const panePlan: string[] = []
    for (const s of data.series) {
      if (s.group !== 'pane' || !on.has(s.key)) continue
      if (s.key === 'volume' && data.volume.length === 0) continue
      if (s.key === 'rsi14' && data.panes.rsi14.length === 0) continue
      if (s.key === 'adx14' && data.panes.adx14.length === 0) continue
      if (s.key === 'macd' && data.panes.macd.length === 0) continue
      panePlan.push(s.key)
    }
    const paneOf = (key: string) => panePlan.indexOf(key) + 1 // 0 is price

    // ------------------------------------------------------------ price pane (0)
    const candles = chart.addSeries(
      CandlestickSeries,
      {
        upColor: UP,
        downColor: DOWN,
        borderUpColor: UP,
        borderDownColor: DOWN,
        wickUpColor: UP,
        wickDownColor: DOWN,
        priceFormat: { type: 'price', precision: 2, minMove: data.meta.minMove ?? 0.01 },
      },
      0,
    )
    candles.setData(data.bars as unknown as Parameters<typeof candles.setData>[0])

    const overlayRefs: Record<string, ISeriesApi<'Line'>> = {}
    const OVERLAY_STYLE: Record<string, { color: string; style: LineStyle; width: 1 | 2 }> = {
      sma20: { color: SMA20, style: LineStyle.Solid, width: 2 },
      sma100: { color: SMA100, style: LineStyle.Solid, width: 1 },
      sma200: { color: SMA200, style: LineStyle.Solid, width: 2 },
      donch55_hi: { color: DONCH_HI, style: LineStyle.Dashed, width: 1 },
      donch55_lo: { color: DONCH_LO, style: LineStyle.Dashed, width: 1 },
      donch20_lo: { color: DONCH20_LO, style: LineStyle.Dotted, width: 1 },
    }

    for (const spec of data.series) {
      if (spec.group !== 'overlay' || !on.has(spec.key)) continue
      const pts = data.overlays[spec.key]
      if (!pts || pts.length === 0) continue
      const st = OVERLAY_STYLE[spec.key] ?? {
        color: '#9AA5B1',
        style: LineStyle.Solid,
        width: 1 as const,
      }
      const ser = chart.addSeries(
        LineSeries,
        {
          color: st.color,
          lineWidth: st.width,
          lineStyle: st.style,
          title: spec.label,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        },
        0,
      )
      ser.setData(pts as unknown as Parameters<typeof ser.setData>[0])
      overlayRefs[spec.key] = ser
    }

    for (const pl of data.priceLines) {
      // S/R lines obey their own toggle. Entry, stop and 52w high are not toggleable
      // -- they are the trade's geometry and hiding them would be hiding the point of
      // the chart -- but the zones are an overlay like any other.
      if (pl.sr && !on.has('sr')) continue
      candles.createPriceLine({
        price: pl.price,
        color: pl.color,
        lineWidth: 1,
        lineStyle: pl.lineStyle === 2 ? LineStyle.Dashed : LineStyle.Solid,
        axisLabelVisible: true,
        title: pl.title,
      })
    }
    if (data.markers.length > 0) {
      createSeriesMarkers<Time>(candles, data.markers as SeriesMarker<Time>[])
    }

    // ------------------------------------------------------------------- volume
    if (panePlan.includes('volume')) {
      const vol = chart.addSeries(
        HistogramSeries,
        { priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false },
        paneOf('volume'),
      )
      vol.setData(data.volume as unknown as Parameters<typeof vol.setData>[0])
    }

    // ---------------------------------------------------------------------- RSI
    if (panePlan.includes('rsi14')) {
      const rsi = chart.addSeries(
        LineSeries,
        {
          color: RSI_COLOR,
          lineWidth: 1,
          title: 'RSI 14',
          priceLineVisible: false,
          // RSI is bounded; autoscaling makes 45-55 look like a violent swing.
          autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }),
        },
        paneOf('rsi14'),
      )
      rsi.setData(data.panes.rsi14 as unknown as Parameters<typeof rsi.setData>[0])
      for (const g of data.meta.rsi_guides ?? [30, 70]) {
        rsi.createPriceLine({
          price: g, color: GUIDE, lineWidth: 1,
          lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: String(g),
        })
      }
    }

    // ---------------------------------------------------------------------- ADX
    if (panePlan.includes('adx14')) {
      const adx = chart.addSeries(
        LineSeries,
        {
          color: ADX_COLOR,
          lineWidth: 1,
          title: 'ADX 14',
          priceLineVisible: false,
          autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }),
        },
        paneOf('adx14'),
      )
      adx.setData(data.panes.adx14 as unknown as Parameters<typeof adx.setData>[0])
      for (const g of data.meta.adx_guides ?? [25]) {
        adx.createPriceLine({
          price: g, color: GUIDE, lineWidth: 1,
          lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: String(g),
        })
      }
    }

    // --------------------------------------------------------------------- MACD
    // Histogram FIRST so the two lines draw over the bars rather than under them.
    if (panePlan.includes('macd')) {
      const pane = paneOf('macd')
      if (data.panes.macd_hist.length > 0) {
        const hist = chart.addSeries(
          HistogramSeries,
          { priceLineVisible: false, lastValueVisible: false, title: 'MACD hist' },
          pane,
        )
        hist.setData(data.panes.macd_hist as unknown as Parameters<typeof hist.setData>[0])
      }
      const line = chart.addSeries(
        LineSeries,
        { color: MACD_COLOR, lineWidth: 2, title: 'MACD', priceLineVisible: false },
        pane,
      )
      line.setData(data.panes.macd as unknown as Parameters<typeof line.setData>[0])

      const sig = chart.addSeries(
        LineSeries,
        {
          color: MACD_SIGNAL_COLOR,
          lineWidth: 1,
          title: 'Signal',
          priceLineVisible: false,
        },
        pane,
      )
      sig.setData(data.panes.macd_signal as unknown as Parameters<typeof sig.setData>[0])

      // Zero line: MACD's sign is the whole point, and without it the reader has to
      // find zero on an axis that moves with the data.
      line.createPriceLine({
        price: 0, color: GUIDE, lineWidth: 1,
        lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: '0',
      })
    }

    // -------------------------------------------------------------- pane heights
    const panes = chart.panes()
    const each = Math.max(60, Math.round((height * 0.42) / Math.max(1, panePlan.length)))
    panePlan.forEach((_k, i) => panes[i + 1]?.setHeight(each))

    // ---------------------------------------------------------------- crosshair
    const onMove = (param: MouseEventParams<Time>) => {
      if (!param.time || !param.point) {
        setLegend('')
        return
      }
      const bar = param.seriesData.get(candles) as
        | { open: number; high: number; low: number; close: number }
        | undefined
      if (!bar) {
        setLegend('')
        return
      }
      const parts = [
        `${param.time}`,
        `O ${num(bar.open)}  H ${num(bar.high)}  L ${num(bar.low)}  C ${num(bar.close)}`,
      ]
      for (const [key, ser] of Object.entries(overlayRefs)) {
        const d = param.seriesData.get(ser) as { value: number } | undefined
        if (d?.value !== undefined) {
          const label = data.series.find((s) => s.key === key)?.label ?? key
          parts.push(`${label} ${num(d.value)}`)
        }
      }
      setLegend(parts.join('   ·   '))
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
  }, [data, height, on])

  const overlays = data.series.filter((s) => s.group === 'overlay')
  const panesList = data.series.filter((s) => s.group === 'pane')

  return (
    <div className="chart-wrap">
      <div className="chart-toggles">
        <span className="chart-toggles__label">Overlays</span>
        {overlays.map((s) => (
          <button
            key={s.key}
            className={`chip${on.has(s.key) ? ' chip--on' : ''}`}
            onClick={() => toggle(s.key)}
          >
            {s.label}
          </button>
        ))}
        <span className="chart-toggles__sep" />
        <span className="chart-toggles__label">Panes</span>
        {panesList.map((s) => (
          <button
            key={s.key}
            className={`chip${on.has(s.key) ? ' chip--on' : ''}`}
            onClick={() => toggle(s.key)}
          >
            {s.label}
          </button>
        ))}
      </div>

      <div className="chart-legend" aria-live="polite">
        {legend || (
          <span className="chart-legend__hint">
            Adjusted prices · hover for values · click chips to add or remove indicators
          </span>
        )}
      </div>
      <div ref={containerRef} className="chart-host" />
    </div>
  )
}

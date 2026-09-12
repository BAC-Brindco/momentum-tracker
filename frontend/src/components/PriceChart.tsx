import { useEffect, useMemo, useRef, useState } from 'react'
import {
  createChart,
  createSeriesMarkers,
  AreaSeries,
  BarSeries,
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
import { num, shareCount } from '../lib/format'
import { chartPalette, type ChartPalette } from '../lib/theme'
// Rendered by the chart rather than beside it: the table is the chart's control
// surface for the S/R lines, so the two have to share state and stay adjacent.
import LevelsTable from './LevelsTable'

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
// Line and area price series are one colour, so they use the house accent rather than
// up/down green-red -- a single-colour line coloured "up" would be asserting a
// direction the whole series does not have.
// Deliberately grey: the median line is a reference, not a signal, and colouring it
// would put it in competition with the bars it exists to measure.

// Price against each indicator pane. 4:1 keeps the candles readable with three panes
// open, which is the default layout.
const PRICE_STRETCH = 4
const INDICATOR_STRETCH = 1

// HOW THE PRICE SERIES IS DRAWN.
//
// Candles carry four numbers per bar and are what a breakout is actually read from --
// the close relative to the open, the wick that got rejected. They are the default and
// should stay it.
//
// But four numbers per bar over 790 bars is a lot of ink, and when the question is
// "what is the shape of this trend" the candles are noise around an answer a single
// line gives immediately. That is the case for Line, and it is the same reason the
// shortlist's sparkline is a line rather than 60 tiny candles.
//
// Area is Line with the region beneath it filled: better for one long trend at a
// glance, worse when overlays cross it, which is why it is offered rather than
// substituted. Bars (OHLC) are candles without the body fill, for anyone who reads
// them that way.
const CHART_TYPES = [
  { key: 'candles', label: 'Candles', hint: 'Open, high, low and close per session — what a breakout is read from' },
  { key: 'line', label: 'Line', hint: 'Closes only. Least ink: best for reading the shape of a trend' },
  { key: 'area', label: 'Area', hint: 'Closes with the area beneath filled' },
  { key: 'bars', label: 'Bars', hint: 'OHLC bars — candles without the body fill' },
] as const

type ChartType = (typeof CHART_TYPES)[number]['key']

// Trendlines and pattern outlines. Dimmer and thinner than price and than the trade
// geometry: they are drawings over history, and they must not out-shout the bars.
// Must match history.COLORS sr_support / sr_resistance so a chip's swatch is the
// colour of the line it switches.

// Takes the palette rather than closing over constants: the colours are per-theme
// now, so there is no module-level value to close over.
function patternColor(state: string, P: ChartPalette): string {
  if (state === 'confirmed') return P.up
  if (state === 'invalidated' || state === 'failed') return P.guide
  return P.pattern
}

export default function PriceChart({ data, height = 560 }: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [legend, setLegend] = useState<string>('')

  const defaults = useMemo(
    () => new Set(data.series.filter((s) => s.default).map((s) => s.key)),
    [data.series],
  )
  const [on, setOn] = useState<Set<string>>(defaults)
  useEffect(() => setOn(defaults), [defaults])

  // Which S/R zones are hidden. Held HERE rather than in the table, because this is
  // what draws the lines -- a table that owned the state could drift out of step with
  // the chart it annotates. The table is the control surface; this is the truth.
  // Reset when the security changes, since zone ids are per-chart.
  const [hiddenZones, setHiddenZones] = useState<Set<number>>(new Set())
  useEffect(() => setHiddenZones(new Set()), [data.isin])

  const [chartType, setChartType] = useState<ChartType>('candles')

  // The canvas reads its colours once per effect run, so a theme change has to
  // re-run the effect. App dispatches this after flipping data-theme; a counter is
  // enough to invalidate, and avoids threading theme state through the tree just to
  // reach one canvas.
  const [themeTick, setThemeTick] = useState(0)
  useEffect(() => {
    const bump = () => setThemeTick((n) => n + 1)
    window.addEventListener('mt:theme', bump)
    return () => window.removeEventListener('mt:theme', bump)
  }, [])

  const toggleZone = (id: number) =>
    setHiddenZones((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  const toggleAllZones = (show: boolean) =>
    setHiddenZones(show ? new Set() : new Set((data.levels?.zones ?? []).map((z) => z.id)))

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

    // THE CHART'S PALETTE COMES FROM THE THEME, NOT FROM THIS FILE.
    // These were 23 hardcoded hex literals tuned against the dark background, which
    // is exactly why the chart could not follow a light theme: a <canvas> cannot
    // resolve a CSS variable, so the colours have to be read out and handed over.
    // lib/theme.ts does the reading; index.css holds the values, next to every other
    // token, so the chart and the UI around it cannot drift apart.
    const P = chartPalette()
    const CHART_BG = P.bg
    const CHART_TEXT = P.text
    const CHART_GRID = P.grid
    const CHART_BORDER = P.border
    const GUIDE = P.guide
    const UP = P.up
    const DOWN = P.down
    const LINE_PRICE = P.line
    const SMA20 = P.sma20
    const SMA100 = P.sma100
    const SMA200 = P.sma200
    const DONCH_HI = P.donch
    const DONCH_LO = P.donch
    const DONCH20_LO = P.guide
    const RSI_COLOR = P.line
    const ADX_COLOR = P.sma200
    const MACD_COLOR = P.line
    const MACD_SIGNAL_COLOR = P.sma200
    const VOL_MEDIAN = P.volMedian
    const TREND_SUPPORT = P.trendSupport
    const TREND_RESISTANCE = P.trendResist

    const chart = createChart(el, {
      width: el.clientWidth,
      height,
      layout: {
        background: { color: CHART_BG },
        textColor: CHART_TEXT,
        fontFamily: "'Montserrat', system-ui, sans-serif",
        fontSize: 11,
        panes: { separatorColor: CHART_BORDER, separatorHoverColor: P.guide, enableResize: true },
      },
      grid: { vertLines: { color: CHART_GRID }, horzLines: { color: CHART_GRID } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: CHART_BORDER, scaleMargins: { top: 0.08, bottom: 0.08 } },
      timeScale: { borderColor: CHART_BORDER, rightOffset: 6, timeVisible: false },
      // NO global priceFormatter here, deliberately.
      //
      // localization.priceFormatter applies to EVERY pane and overrides each series'
      // own priceFormat, which is why the volume axis read "100000.00" and the RSI
      // axis "100.00" -- share counts and a bounded oscillator both formatted as if
      // they were rupees. Removing it costs nothing: lightweight-charts already
      // defaults to price/precision 2, which is all this line was doing, and the
      // candles declare that explicitly anyway.
      //
      // With it gone, the volume series' custom lakh/crore formatter takes effect.
      localization: {},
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
    // One variable holds the price series whatever its type, because everything after
    // this -- price lines, markers, the crosshair legend -- attaches to "the price
    // series" and should not care which shape it is.
    const priceFormat = {
      type: 'price' as const,
      precision: 2,
      minMove: data.meta.minMove ?? 0.01,
    }
    let candles: ISeriesApi<'Candlestick' | 'Line' | 'Area' | 'Bar'>

    if (chartType === 'line' || chartType === 'area') {
      // Closes only. Derived here rather than fetched separately: the close is already
      // in every bar, and a second request for the same numbers could disagree with
      // the first.
      const closes = data.bars.map((b) => ({ time: b.time, value: b.close }))
      const ser = chart.addSeries(
        chartType === 'line' ? LineSeries : AreaSeries,
        chartType === 'line'
          ? { color: LINE_PRICE, lineWidth: 2, priceFormat }
          : {
              lineColor: LINE_PRICE,
              topColor: 'rgba(91,141,255,0.28)',
              bottomColor: 'rgba(91,141,255,0.02)',
              lineWidth: 2,
              priceFormat,
            },
        0,
      )
      ser.setData(closes as unknown as Parameters<typeof ser.setData>[0])
      candles = ser as unknown as typeof candles
    } else if (chartType === 'bars') {
      const ser = chart.addSeries(
        BarSeries,
        { upColor: UP, downColor: DOWN, thinBars: false, priceFormat },
        0,
      )
      ser.setData(data.bars as unknown as Parameters<typeof ser.setData>[0])
      candles = ser as unknown as typeof candles
    } else {
      const ser = chart.addSeries(
        CandlestickSeries,
        {
          upColor: UP,
          downColor: DOWN,
          borderUpColor: UP,
          borderDownColor: DOWN,
          wickUpColor: UP,
          wickDownColor: DOWN,
          priceFormat,
        },
        0,
      )
      ser.setData(data.bars as unknown as Parameters<typeof ser.setData>[0])
      candles = ser as unknown as typeof candles
    }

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
        color: P.volMedian,
        style: LineStyle.Solid,
        width: 1 as const,
      }
      const ser = chart.addSeries(
        LineSeries,
        {
          color: st.color,
          lineWidth: st.width,
          lineStyle: st.style,
          // NO title. lastValueVisible:false suppresses the VALUE on the price axis
          // but a series with a title still gets a title label there -- which is why
          // the axis carried "SMA 20", "SMA 100", "SMA 200", "Donchian 55 hi" and
          // "Donchian 55 lo" stacked on top of the prices actually being read, next to
          // entry, stop, 52w high and up to six S/R lines.
          //
          // The names are not lost: the legend above the chart names every overlay
          // with its value under the cursor, which is both more legible and more
          // useful than a static label at the last bar.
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
      // S/R lines obey their own toggle, and each zone obeys its own row in the table
      // below. Entry, stop and 52w high are not toggleable -- they are the trade's
      // geometry and hiding them would be hiding the point of the chart.
      if (pl.sr && !on.has('sr')) continue
      if (pl.sr && pl.srId !== undefined && hiddenZones.has(pl.srId)) continue
      candles.createPriceLine({
        price: pl.price,
        color: pl.color,
        lineWidth: 1,
        lineStyle: pl.lineStyle === 2 ? LineStyle.Dashed : LineStyle.Solid,
        axisLabelVisible: true,
        title: pl.title,
      })
    }
    // ------------------------------------------------- trendlines and patterns
    // Both are drawn as ordinary two-point line series. Lightweight Charts plots a
    // series at whatever times it is given, so a straight line needs exactly two
    // points -- sending a value per bar would be inventing data to describe a line
    // that is defined by its endpoints.
    const drawPolyline = (
      pts: { time: string; value: number }[],
      color: string,
      style: LineStyle,
      width: 1 | 2 = 1,
    ) => {
      if (!pts || pts.length < 2) return
      const ser = chart.addSeries(
        LineSeries,
        {
          color,
          lineWidth: width,
          lineStyle: style,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        },
        0,
      )
      ser.setData(pts as unknown as Parameters<typeof ser.setData>[0])
    }

    if (on.has('trendlines')) {
      for (const tl of data.shapes?.trendlines ?? []) {
        drawPolyline(
          tl.points,
          tl.kind === 'support' ? TREND_SUPPORT : TREND_RESISTANCE,
          // A broken trendline is drawn dotted: it is still where it is, but price has
          // been through it, and a solid line would claim it is still holding.
          tl.broken ? LineStyle.Dotted : LineStyle.Solid,
        )
      }
    }

    if (on.has('patterns')) {
      for (const pat of data.shapes?.patterns ?? []) {
        const col = patternColor(pat.state, P)
        // The shape itself: the zig-zag through the pivots for a reversal pattern,
        // or the two converging boundaries for a triangle, rectangle or flag.
        drawPolyline(pat.points, col, LineStyle.Solid, 2)
        if (pat.upper) drawPolyline(pat.upper, col, LineStyle.Solid, 1)
        if (pat.lower) drawPolyline(pat.lower, col, LineStyle.Solid, 1)
        if (pat.neckline !== undefined && pat.neckline !== null && pat.points?.length) {
          drawPolyline(
            [
              { time: pat.points[0].time, value: pat.neckline },
              { time: pat.points[pat.points.length - 1].time, value: pat.neckline },
            ],
            col,
            LineStyle.Dashed,
          )
        }
      }
    }

    if (data.markers.length > 0) {
      createSeriesMarkers<Time>(candles, data.markers as SeriesMarker<Time>[])
    }

    // ------------------------------------------------------------------- volume
    //
    // THE PANE IS SCALED TO A CAP, NOT TO ITS TALLEST BAR
    // Autoscaled, the volume pane is governed by its single largest bar, and across a
    // sample of eight names that bar ran 42x to 115x the median. A typical session
    // therefore rendered under 1% of the pane height -- so the pane, whose entire job
    // is to answer "was today busy?", could not answer it for any day but the outlier.
    //
    // The backend supplies a cap at 5x the median (measured; see history.py), and the
    // autoscale provider clamps the range to it. Bars above the cap are drawn clipped
    // and in a distinct colour, and the count is printed under the chart -- clipping
    // loses information, so it is made visible rather than smuggled.
    //
    // The base implementation is consulted rather than replaced, so zooming into a
    // quiet stretch still scales DOWN to fit it. The cap only ever prevents one spike
    // from scaling everything up.
    if (panePlan.includes('volume')) {
      const cap = data.meta.volume_cap
      const vol = chart.addSeries(
        HistogramSeries,
        {
          // 'custom' rather than the built-in 'volume': the chart sets a global
          // localization.priceFormatter of p.toFixed(2) for prices, which wins over
          // the built-in and was rendering share counts as "100000.00". A per-series
          // custom formatter takes precedence back, and lakhs/crores is how an Indian
          // desk reads volume anyway.
          priceFormat: { type: 'custom', formatter: shareCount, minMove: 1 },
          priceLineVisible: false,
          lastValueVisible: false,
          autoscaleInfoProvider: cap
            ? (orig: () => { priceRange: { minValue: number; maxValue: number } } | null) => {
                const res = orig()
                if (!res?.priceRange) return res
                return {
                  ...res,
                  priceRange: {
                    minValue: 0,
                    maxValue: Math.min(res.priceRange.maxValue, cap),
                  },
                }
              }
            : undefined,
        },
        paneOf('volume'),
      )
      vol.setData(data.volume as unknown as Parameters<typeof vol.setData>[0])
      // Bars sit on the pane floor instead of floating in a centred band.
      vol.priceScale().applyOptions({ scaleMargins: { top: 0.12, bottom: 0 } })

      // The median line is what turns the pane from "some numbers" into a judgement:
      // taller than the line is a busy day, and because the cap is a fixed multiple of
      // that median the line sits at the same height on every chart.
      if (data.panes.volume_med?.length) {
        const med = chart.addSeries(
          LineSeries,
          {
            color: VOL_MEDIAN,
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            priceLineVisible: false,
            lastValueVisible: false,
            // Same formatter as the bars it sits over: two series sharing a pane with
            // different formats makes one axis show two conventions.
            priceFormat: { type: 'custom', formatter: shareCount, minMove: 1 },
            title: 'median 20d',
            crosshairMarkerVisible: false,
          },
          paneOf('volume'),
        )
        med.setData(
          data.panes.volume_med as unknown as Parameters<typeof med.setData>[0],
        )
      }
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
    // Pane heights. MUST run after every addSeries above: chart.panes() only returns
    // panes that exist, and the indicator panes are created by the addSeries calls
    // themselves. Setting stretch factors earlier silently sized pane 0 alone and left
    // the rest to the default, which is the bug this comment exists to prevent
    // recurring -- it looks like it worked, because the chart still renders.
    //
    // Left to the default every pane gets a similar share, so price ends up with
    // barely more room than ADX. Price gets the bulk; the indicator panes get enough
    // to show shape and no more.
    try {
      const panes = chart.panes()
      panes[0]?.setStretchFactor(PRICE_STRETCH)
      for (let i = 1; i < panes.length; i++) {
        panes[i]?.setStretchFactor(INDICATOR_STRETCH)
      }
    } catch {
      /* a layout API failure must not take the chart down */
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
  }, [data, height, on, hiddenZones, chartType, themeTick])

  // SHAPE-ONLY overlays are pulled out of the generic list and given their own row.
  // Lumping "SMA 20" with "Patterns" and six individual price levels in one long wrap
  // of identical chips is what made the bar unreadable: nothing signalled that they
  // are different KINDS of thing, so the eye had to read every label to find one.
  const SHAPE_KEYS = new Set(['sr', 'trendlines', 'patterns'])
  const overlays = data.series.filter(
    (s) => s.group === 'overlay' && !SHAPE_KEYS.has(s.key),
  )
  const shapeToggles = data.series.filter(
    (s) => s.group === 'overlay' && SHAPE_KEYS.has(s.key),
  )
  const panesList = data.series.filter((s) => s.group === 'pane')
  const zones = data.levels?.zones ?? []
  const srOn = on.has('sr')

  return (
    <div className="chart-wrap">
      {/* THE CONTROL BAR, IN LABELLED ROWS.
          Four groups, each on its own line with its name at the left: what the price
          is drawn AS, what is laid over it, which shapes are marked, and what sits
          below it. One flat wrap of twelve identical chips forced you to read every
          label to find one; grouping means you look at one row. */}
      <div className="ctl">
        <div className="ctl__row">
          <span className="ctl__label">Chart</span>
          <div className="seg">
            {CHART_TYPES.map((t) => (
              <button
                key={t.key}
                type="button"
                className={`seg__btn${chartType === t.key ? ' seg__btn--on' : ''}`}
                onClick={() => setChartType(t.key)}
                title={t.hint}
              >
                {t.label}
              </button>
            ))}
          </div>

          <span className="ctl__label ctl__label--gap">Panes</span>
          {panesList.map((s) => (
            <button
              key={s.key}
              type="button"
              className={`chip${on.has(s.key) ? ' chip--on' : ''}`}
              onClick={() => toggle(s.key)}
            >
              {s.label}
            </button>
          ))}
        </div>

        <div className="ctl__row">
          <span className="ctl__label">Overlays</span>
          {overlays.map((s) => (
            <button
              key={s.key}
              type="button"
              className={`chip${on.has(s.key) ? ' chip--on' : ''}`}
              onClick={() => toggle(s.key)}
            >
              {s.label}
            </button>
          ))}
        </div>

        <div className="ctl__row">
          <span className="ctl__label">Shapes</span>
          {shapeToggles.map((s) => (
            <button
              key={s.key}
              type="button"
              className={`chip${on.has(s.key) ? ' chip--on' : ''}`}
              onClick={() => toggle(s.key)}
              title={
                s.key === 'trendlines'
                  ? `${data.shapes?.trendlines?.length ?? 0} trendline(s) fitted through swing pivots`
                  : s.key === 'patterns'
                    ? `${data.shapes?.patterns?.length ?? 0} pattern(s) found`
                    : `${zones.length} support/resistance zone(s)`
              }
            >
              {s.label}
              {s.key === 'trendlines' && (data.shapes?.trendlines?.length ?? 0) > 0 && (
                <span className="chip__n">{data.shapes?.trendlines?.length}</span>
              )}
              {s.key === 'patterns' && (data.shapes?.patterns?.length ?? 0) > 0 && (
                <span className="chip__n">{data.shapes?.patterns?.length}</span>
              )}
            </button>
          ))}

          {/* EVERY ZONE INDIVIDUALLY, right here under the overlays rather than only
              as rows in the table below. Each chip shows the price it controls, so
              choosing which levels to see is a decision made against numbers instead
              of against "S x2" three times over. Disabled-looking when the master S/R
              toggle is off, because a chip that cannot do anything should say so. */}
          {zones.length > 0 && <span className="ctl__sep" />}
          {zones.map((z) => {
            const off = hiddenZones.has(z.id) || !srOn
            return (
              <button
                key={z.id}
                type="button"
                className={`chip chip--lvl${off ? '' : ' chip--on'}`}
                onClick={() => {
                  if (!srOn) toggle('sr')
                  if (hiddenZones.has(z.id) || !srOn) {
                    setHiddenZones((prev) => {
                      const next = new Set(prev)
                      next.delete(z.id)
                      return next
                    })
                  } else {
                    toggleZone(z.id)
                  }
                }}
                title={
                  `${z.kind === 'support' ? 'Support' : 'Resistance'} ` +
                  `${num(z.lo, 2)}–${num(z.hi, 2)} · ${z.touches} touches · ` +
                  `${Math.abs(z.dist_atr).toFixed(1)} ATR away · last touched ${z.last_touch}`
                }
              >
                <span
                  className="chip__swatch"
                  style={{
                    background:
                      z.kind === 'support'
                        ? 'var(--chart-sr-support)'
                        : 'var(--chart-sr-resist)',
                  }}
                  aria-hidden
                />
                {z.kind === 'support' ? 'S' : 'R'} {num(z.mid, 2)}
              </button>
            )
          })}
        </div>
      </div>

      <div className="chart-legend" aria-live="polite">
        {legend || (
          <span className="chart-legend__hint">
            Adjusted prices · hover for values · click chips to add or remove indicators
          </span>
        )}
      </div>
      <div ref={containerRef} className="chart-host" />

      {/* What was found, in words. A line on a chart says "there is a shape here";
          it cannot say the break came on 3.9x median volume, or that this double top
          was invalidated a session ago. Those are the facts that decide whether the
          drawing matters. */}
      {on.has('patterns') && (data.shapes?.patterns?.length ?? 0) > 0 && (
        <div className="pats">
          <div className="pats__head">
            <span className="pats__title">Patterns</span>
            <span className="pats__sub">
              {data.shapes?.found} found over {data.shapes?.lookback_sessions} sessions ·{' '}
              {data.shapes?.aged_out} resolved too long ago to matter, dropped
            </span>
          </div>
          <div className="pats__grid">
            {(data.shapes?.patterns ?? []).map((pt) => (
              <div key={pt.id} className={`pat pat--${pt.state}`}>
                <div className="pat__top">
                  <span className="pat__name">{pt.label}</span>
                  <span className={`pat__state pat__state--${pt.state}`}>{pt.state}</span>
                </div>
                <div className="pat__meta">
                  <span className={`pat__bias pat__bias--${pt.bias}`}>{pt.bias}</span>
                  {pt.direction && <> · broke {pt.direction}</>}
                  {pt.bars_since_break !== null && <> {pt.bars_since_break}d ago</>}
                </div>
                <div className="pat__meta">
                  {pt.volume_confirms === null ? (
                    'volume not measurable'
                  ) : pt.volume_confirms ? (
                    <span className="gain">volume confirmed ×{pt.volume_ratio}</span>
                  ) : (
                    <span className="warn" title="Low volume on the break is the classic fakeout signature">
                      low volume ×{pt.volume_ratio}
                    </span>
                  )}
                </div>
                {pt.target != null && (
                  <div className="pat__meta muted" title={pt.target_basis}>
                    measured target {num(pt.target, 2)}
                  </div>
                )}
              </div>
            ))}
          </div>
          <div className="pats__note">
            {data.shapes?.notes?.states} {data.shapes?.notes?.unvalidated}{' '}
            {data.shapes?.notes?.targets}
          </div>
        </div>
      )}

      <LevelsTable
        levels={data.levels}
        hidden={hiddenZones}
        onToggle={toggleZone}
        onToggleAll={toggleAllZones}
      />

      {/* Clipping is a real loss of information, so it is stated rather than left for
          the reader to notice. Only shown when the volume pane is actually open and
          something was actually clipped -- a note about a pane you are not looking at
          is noise. */}
      {on.has('volume') && (data.meta.volume_clipped ?? 0) > 0 && (
        <div className="chart-note chart-note--vol">
          Volume is scaled to {data.meta.volume_cap_mult}x its 20-day median (dashed
          grey line) so ordinary sessions stay readable — the largest bar here is many
          times that.{' '}
          <strong>{data.meta.volume_clipped}</strong> bar
          {data.meta.volume_clipped === 1 ? ' rises' : 's rise'} above the scale and{' '}
          {data.meta.volume_clipped === 1 ? 'is' : 'are'} drawn clipped, in amber.
        </div>
      )}
    </div>
  )
}

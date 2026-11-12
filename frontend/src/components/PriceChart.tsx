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
  LineType,
  CrosshairMode,
  type ISeriesApi,
  type MouseEventParams,
  type SeriesMarker,
  type Time,
} from 'lightweight-charts'
import type { ChartPattern, DealDay, History, OptionSession, PriceLine, VolumePoint } from '../lib/api'
import { crore, num, shareCount } from '../lib/format'
import { useLiveQuotes, todayIST } from '../lib/live'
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
  // Lines a sibling panel contributes -- the options panel's OI walls and max pain.
  // Drawn exactly like the backend's priceLines; colours come from data.colors.
  extraLines?: PriceLine[]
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
const VOLUME_STRETCH = 2.2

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

// Short on-chart label for a pattern. The full name and the numbers are in the card
// under the chart; the label only has to say WHICH shape this outline is.
const PATTERN_SHORT: Record<string, string> = {
  double_top: 'Double top',
  double_bottom: 'Double bottom',
  triple_top: 'Triple top',
  triple_bottom: 'Triple bottom',
  head_and_shoulders: 'H&S',
  inverse_head_and_shoulders: 'Inv H&S',
  rectangle: 'Rectangle',
  ascending_triangle: 'Asc triangle',
  descending_triangle: 'Desc triangle',
  symmetrical_triangle: 'Sym triangle',
  rising_wedge: 'Rising wedge',
  falling_wedge: 'Falling wedge',
  ascending_channel: 'Up channel',
  descending_channel: 'Down channel',
  broadening: 'Broadening',
  flag: 'Flag',
  pennant: 'Pennant',
  cup_and_handle: 'Cup & handle',
}
const STATE_GLYPH: Record<string, string> = {
  confirmed: '✓',
  forming: '…',
  failed: '✗',
  invalidated: '✗',
}

// ------------------------------------------------------------------ volume scale
// HOW THE VOLUME PANE IS SCALED
// Linear, one 100x results-day bar flattens every other session to a sliver. The old
// fix capped the scale at 5x the median and drew everything above it at one height,
// which made every busy day look identical -- a 6x day and a 60x day were the same
// amber stub. Square root is the default now: it compresses a 100x spike to 10x the
// median's height, so ordinary days stay readable, while keeping every bar's ORDER
// and the gaps between spikes. Log compresses harder; Linear is the raw truth.
// The axis labels and the tooltip always print real share counts.
const VOL_SCALES = [
  { key: 'sqrt', label: '√', hint: 'Square-root scale (default): spikes keep their order and differences, ordinary days stay visible' },
  { key: 'log', label: 'Log', hint: 'Logarithmic scale: equal ratios are equal heights' },
  { key: 'linear', label: 'Linear', hint: 'Raw scale: heights proportional to shares traded' },
] as const
type VolScale = (typeof VOL_SCALES)[number]['key']

function volFwd(mode: VolScale): (v: number) => number {
  if (mode === 'sqrt') return (v) => Math.sqrt(Math.max(0, v))
  if (mode === 'log') return (v) => Math.log10(1 + Math.max(0, v))
  return (v) => v
}
function volInv(mode: VolScale): (y: number) => number {
  if (mode === 'sqrt') return (y) => y * y
  if (mode === 'log') return (y) => Math.pow(10, y) - 1
  return (y) => y
}

function dealText(d: DealDay): string {
  const kinds = d.kinds.map((k) => k.toUpperCase()).join('+')
  const side = d.side === 'buy' ? 'BUY' : d.side === 'sell' ? 'SELL' : 'B/S'
  const cr = d.buy_cr + d.sell_cr
  return `${kinds} ${side}${cr ? ` ₹${cr >= 100 ? Math.round(cr) : cr.toFixed(1)}cr` : ''}`
}

// A drag-measured span between two sessions. Held as TIMES, not pixels, so it
// survives a pan, a zoom and a full chart rebuild (toggling a pane re-creates the
// chart); the pixels are recomputed from the times on every redraw.
interface Measure {
  a: string
  b: string
  dragging: boolean
}

interface Tip {
  x: number
  y: number
  time: string
  bar?: { open: number; high: number; low: number; close: number }
  vol?: VolumePoint
  deal?: DealDay
  opt?: OptionSession
  live?: boolean
}

// One toggle chip, several series. "OI walls" is three stepped lines and the cone is
// its two edges; a chip per line would be six chips for two ideas.
const COMPOSITE: Record<string, string[]> = {
  walls: ['put_wall', 'call_wall', 'max_pain'],
  cone: ['cone_hi', 'cone_lo'],
}
const SUB_LABEL: Record<string, string> = {
  put_wall: 'Put wall',
  call_wall: 'Call wall',
  max_pain: 'Max pain',
  cone_hi: 'Cone +1σ',
  cone_lo: 'Cone −1σ',
}
const BU_LABEL: Record<string, string> = {
  long_buildup: 'Long build-up',
  short_buildup: 'Short build-up',
  short_covering: 'Short covering',
  long_unwinding: 'Long unwinding',
  flat: 'Flat',
}

export default function PriceChart({ data, height = 680, extraLines }: Props) {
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
  const [volScale, setVolScale] = useState<VolScale>('sqrt')
  const [tip, setTip] = useState<Tip | null>(null)

  // Patterns hidden one at a time, like the S/R zones. Reset per security.
  const [hiddenPats, setHiddenPats] = useState<Set<number>>(new Set())
  useEffect(() => setHiddenPats(new Set()), [data.isin])
  const togglePat = (id: number) =>
    setHiddenPats((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  // Live quote for this ticker. Drawn as TODAY's forming candle on top of the EOD
  // series, via series.update() in a separate effect so a 5-second poll never
  // rebuilds the chart.
  const { data: liveData } = useLiveQuotes(data.symbol ? [data.symbol] : [])
  const live = data.symbol ? liveData?.quotes?.[data.symbol] : undefined
  const priceRef = useRef<ISeriesApi<'Candlestick' | 'Line' | 'Area' | 'Bar'> | null>(null)
  const volRef = useRef<ISeriesApi<'Histogram'> | null>(null)
  const chartKindRef = useRef<ChartType>('candles')
  const volScaleRef = useRef<VolScale>('sqrt')
  const liveBarRef = useRef<Tip['bar'] & { time: string; volume: number | null } | null>(null)
  const chartRef = useRef<ReturnType<typeof createChart> | null>(null)

  // MEASURE: press on a session, drag to another, read the return between them.
  // Plain drag measures; Shift+drag pans the chart as it used to (the wheel still
  // zooms and scrolls). A click without a drag clears it, as does Esc.
  const [measure, setMeasure] = useState<Measure | null>(null)
  // Bumped on pan, zoom and resize so the overlay's pixel positions follow the chart.
  const [viewTick, setViewTick] = useState(0)
  useEffect(() => setMeasure(null), [data.isin])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMeasure(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const volByTime = useMemo(() => {
    const m = new Map<string, VolumePoint>()
    for (const p of data.volume) m.set(p.time, p)
    return m
  }, [data.volume])
  const dealByTime = useMemo(() => {
    const m = new Map<string, DealDay>()
    for (const d of data.deals?.days ?? []) m.set(d.date, d)
    return m
  }, [data.deals])
  const optByTime = useMemo(() => {
    const m = new Map<string, OptionSession>()
    for (const o of data.options?.sessions ?? []) m.set(o.time, o)
    return m
  }, [data.options])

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
      // A plain drag is the measure tool now; Shift+drag re-enables panning for the
      // length of that one drag (see onDown below). Wheel and axis drags are unchanged.
      handleScroll: { pressedMouseMove: false },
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
      if (s.key === 'iv' && !(data.panes.iv?.length || data.panes.rv20?.length)) continue
      if (s.key === 'fut_oi' && !data.panes.fut_oi_chg?.length) continue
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
    const OVERLAY_STYLE: Record<string, { color: string; style: LineStyle; width: 1 | 2; step?: boolean }> = {
      // Option levels step from session to session: a wall is a strike, and a strike
      // does not drift between two sessions, it jumps.
      put_wall: { color: P.oiPut, style: LineStyle.Dashed, width: 1, step: true },
      call_wall: { color: P.oiCall, style: LineStyle.Dashed, width: 1, step: true },
      max_pain: { color: P.maxPain, style: LineStyle.Dashed, width: 1, step: true },
      cone_hi: { color: P.cone, style: LineStyle.Dotted, width: 1 },
      cone_lo: { color: P.cone, style: LineStyle.Dotted, width: 1 },
      sma5: { color: P.sma5, style: LineStyle.Solid, width: 1 },
      sma10: { color: P.sma10, style: LineStyle.Solid, width: 1 },
      sma20: { color: SMA20, style: LineStyle.Solid, width: 2 },
      sma100: { color: SMA100, style: LineStyle.Solid, width: 1 },
      sma200: { color: SMA200, style: LineStyle.Solid, width: 2 },
      donch55_hi: { color: DONCH_HI, style: LineStyle.Dashed, width: 1 },
      donch55_lo: { color: DONCH_LO, style: LineStyle.Dashed, width: 1 },
      donch20_lo: { color: DONCH20_LO, style: LineStyle.Dotted, width: 1 },
    }

    for (const spec of data.series) {
      if (spec.group !== 'overlay' || !on.has(spec.key)) continue
      for (const key of COMPOSITE[spec.key] ?? [spec.key]) {
      const pts = data.overlays[key]
      if (!pts || pts.length === 0) continue
      const st = OVERLAY_STYLE[key] ?? {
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
          lineType: st.step ? LineType.WithSteps : LineType.Simple,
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
      overlayRefs[key] = ser
      }
    }

    for (const pl of [...data.priceLines, ...(extraLines ?? [])]) {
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
        // Axis labels for the trade's geometry only (entry, stop, 52w high). Up to six
        // S/R zones each stacked an "R x4" / "S x2" tag on the axis, colliding with
        // those three; the zones are named in the Shapes chips and the table below.
        axisLabelVisible: !pl.sr,
        title: pl.sr ? '' : pl.title,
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
          // Shapes never set the price scale. A trendline or a broadening pattern
          // projected to the right edge can reach Rs 400 or Rs 3,700 on a Rs 2,500
          // stock, and fitting it squashed the candles into a tenth of the pane --
          // the main reason the chart read as untidy. The scale fits the candles and
          // overlays; a long line simply runs off the edge.
          autoscaleInfoProvider: () => null,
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

    // Pattern labels: a marker on the price series where each shape ENDS (its break,
    // or its last pivot if still forming), so every outline on the chart carries its
    // name. The outlines alone were three unlabelled zig-zags.
    const patMarkers: SeriesMarker<Time>[] = []
    const barTimes = new Set(data.bars.map((b) => b.time))
    if (on.has('patterns')) {
      for (const pat of data.shapes?.patterns ?? []) {
        if (hiddenPats.has(pat.id)) continue
        const col = patternColor(pat.state, P)
        const endPts = pat.upper ?? pat.points
        const at = endPts?.[endPts.length - 1]?.time ?? pat.to
        if (barTimes.has(at)) {
          const bull = pat.bias === 'bullish' || (pat.bias === 'neutral' && pat.direction === 'up')
          patMarkers.push({
            time: at as Time,
            position: bull ? 'belowBar' : 'aboveBar',
            shape: 'square',
            color: col,
            text: `${PATTERN_SHORT[pat.name] ?? pat.label} ${STATE_GLYPH[pat.state] ?? ''}`,
          })
        }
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

    {
      // Dividends keep their dot but lose the text: they are routine, every one is in
      // the corporate-actions table, and four labels a year crowded the price. Splits,
      // bonuses and demergers keep theirs -- those change the series.
      const marks = (data.markers as SeriesMarker<Time>[]).map((m) =>
        /div/i.test(m.text ?? '') ? { ...m, text: '' } : m,
      )
      const all = [...marks, ...patMarkers].sort((a, b) =>
        String(a.time).localeCompare(String(b.time)),
      )
      if (all.length > 0) createSeriesMarkers<Time>(candles, all)
    }

    // ------------------------------------------------------------------- volume
    //
    // TRUE VALUES ON A COMPRESSED SCALE. The backend sends every bar at its real
    // volume; this draws f(volume) with f = sqrt by default (see VOL_SCALES), and the
    // axis formatter inverts f so the labels still read in real shares. The median
    // line goes through the same f, so "taller than the line" still means "busier
    // than usual".
    const fwd = volFwd(volScale)
    const inv = volInv(volScale)
    const volFmt = (y: number) => shareCount(inv(y))
    if (panePlan.includes('volume')) {
      const vol = chart.addSeries(
        HistogramSeries,
        {
          // 'custom' so share counts read in lakhs/crores rather than "100000.00".
          priceFormat: { type: 'custom', formatter: volFmt, minMove: 0.0001 },
          priceLineVisible: false,
          lastValueVisible: false,
        },
        paneOf('volume'),
      )
      vol.setData(
        data.volume.map((p) => ({ time: p.time, value: fwd(p.value), color: p.color })) as unknown as Parameters<typeof vol.setData>[0],
      )
      // Bars on the pane floor; headroom on top for the deal marks.
      vol.priceScale().applyOptions({ scaleMargins: { top: 0.22, bottom: 0 } })
      volRef.current = vol

      // BULK AND BLOCK DEALS, directly above the volume bar they explain. One mark
      // per session, coloured by side: green all buys, red all sells, blue both.
      // Labels only on the FIRST session of a cluster: deals often run on
      // consecutive days, and a label per arrow stacked into an unreadable block.
      // Every arrow still carries its colour, and the tooltip carries the numbers.
      const dealMarks: SeriesMarker<Time>[] = []
      const volIdx = new Map(data.volume.map((p, i) => [p.time, i]))
      let lastLabelled = -1e9
      for (const d of data.deals?.days ?? []) {
        const i = volIdx.get(d.date)
        if (i === undefined) continue
        const label = i - lastLabelled > 20
        if (label) lastLabelled = i
        dealMarks.push({
          time: d.date as Time,
          position: 'aboveBar',
          shape: 'arrowDown',
          color: d.side === 'buy' ? P.up : d.side === 'sell' ? P.down : P.dealBoth,
          text: label ? dealText(d) : '',
          size: 1.3,
        })
      }
      if (dealMarks.length) createSeriesMarkers<Time>(vol, dealMarks)

      if (data.panes.volume_med?.length) {
        const med = chart.addSeries(
          LineSeries,
          {
            color: VOL_MEDIAN,
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            priceLineVisible: false,
            lastValueVisible: false,
            priceFormat: { type: 'custom', formatter: volFmt, minMove: 0.0001 },
            crosshairMarkerVisible: false,
          },
          paneOf('volume'),
        )
        med.setData(
          data.panes.volume_med.map((p) => ({ time: p.time, value: fwd(p.value) })) as unknown as Parameters<typeof med.setData>[0],
        )
      }
    } else {
      volRef.current = null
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

    // ------------------------------------------------------ implied vs realised
    // ATM implied vol from the option chain against 20-session realised vol, both
    // annualised in vol points. The gap is the variance premium the market charges
    // on this name; a breakout on falling IV reads differently from one on a spike.
    if (panePlan.includes('iv')) {
      const pane = paneOf('iv')
      const ivs = chart.addSeries(
        LineSeries,
        { color: P.ivLine, lineWidth: 2, title: 'IV', priceLineVisible: false, lastValueVisible: true },
        pane,
      )
      ivs.setData((data.panes.iv ?? []) as unknown as Parameters<typeof ivs.setData>[0])
      const rvs = chart.addSeries(
        LineSeries,
        { color: P.rvLine, lineWidth: 1, lineStyle: LineStyle.Dashed, title: 'RV 20', priceLineVisible: false, lastValueVisible: true },
        pane,
      )
      rvs.setData((data.panes.rv20 ?? []) as unknown as Parameters<typeof rvs.setData>[0])
    }

    // ---------------------------------------------------- futures OI change
    // The session's change in total futures open interest, coloured by its build-up
    // quadrant, so a run of green bars under a rising price is longs being added and
    // amber ones are shorts leaving.
    if (panePlan.includes('fut_oi')) {
      const oi = chart.addSeries(
        HistogramSeries,
        {
          priceFormat: { type: 'custom', formatter: (v: number) => `${v.toFixed(1)}%`, minMove: 0.01 },
          priceLineVisible: false, lastValueVisible: false, title: 'Fut OI Δ',
        },
        paneOf('fut_oi'),
      )
      oi.setData((data.panes.fut_oi_chg ?? []) as unknown as Parameters<typeof oi.setData>[0])
      oi.createPriceLine({
        price: 0, color: GUIDE, lineWidth: 1,
        lineStyle: LineStyle.Dashed, axisLabelVisible: false, title: '',
      })
    }

    // -------------------------------------------------------------- pane heights
    // (Sizing is done with stretch factors below; a fixed setHeight here used to
    // fight them and left the volume pane at its minimum.)

    // ---------------------------------------------------------------- crosshair
    // The legend line names every overlay's value; the floating tip carries the
    // session's exact numbers -- OHLC, the REAL volume (not the compressed height),
    // its multiple of the 20-day median, delivery, turnover and any deals that day.
    const onMove = (param: MouseEventParams<Time>) => {
      if (!param.time || !param.point) {
        setLegend('')
        setTip(null)
        return
      }
      const t = String(param.time)
      const bar = param.seriesData.get(candles) as
        | { open?: number; high?: number; low?: number; close?: number; value?: number }
        | undefined
      const lb = liveBarRef.current
      const isLive = !!lb && lb.time === t
      const ohlc =
        isLive && lb
          ? { open: lb.open, high: lb.high, low: lb.low, close: lb.close }
          : bar && bar.open !== undefined
            ? (bar as { open: number; high: number; low: number; close: number })
            : data.bars.find((b) => b.time === t)
      setTip({
        x: param.point.x,
        y: param.point.y,
        time: t,
        bar: ohlc,
        vol: volByTime.get(t),
        deal: dealByTime.get(t),
        opt: optByTime.get(t),
        live: isLive,
      })
      if (!ohlc) {
        setLegend('')
        return
      }
      const parts = [
        `${t}`,
        `O ${num(ohlc.open)}  H ${num(ohlc.high)}  L ${num(ohlc.low)}  C ${num(ohlc.close)}`,
      ]
      for (const [key, ser] of Object.entries(overlayRefs)) {
        const d = param.seriesData.get(ser) as { value: number } | undefined
        if (d?.value !== undefined) {
          const label = SUB_LABEL[key] ?? data.series.find((s) => s.key === key)?.label ?? key
          parts.push(`${label} ${num(d.value)}`)
        }
      }
      setLegend(parts.join(' ,   '))
    }

    priceRef.current = candles
    chartKindRef.current = chartType
    volScaleRef.current = volScale
    // A rebuild (toggle, theme, resize of the data) must not drop today's live candle.
    if (liveBarRef.current) applyLive(liveBarRef.current)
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
        // Volume gets more room than the oscillators: it now carries the deal marks
        // and a compressed scale that needs height to show the differences in.
        panes[i]?.setStretchFactor(
          panePlan[i - 1] === 'volume' ? VOLUME_STRETCH : INDICATOR_STRETCH,
        )
      }
    } catch {
      /* a layout API failure must not take the chart down */
    }

    chart.subscribeCrosshairMove(onMove)
    chart.timeScale().fitContent()

    // ------------------------------------------------------------------ measure
    // Pixel x -> the nearest session, clamped to the first/last bar so a drag that
    // runs off either end still lands on a real day. Logical indices count the time
    // scale's points, which are the bars plus today's live bar when it is appended.
    const sessionAt = (x: number): string | null => {
      const times = data.bars.map((b) => b.time)
      const lb = liveBarRef.current
      if (lb && lb.time > (times[times.length - 1] ?? '')) times.push(lb.time)
      if (!times.length) return null
      const lg = chart.timeScale().coordinateToLogical(x)
      if (lg === null) return null
      const i = Math.min(times.length - 1, Math.max(0, Math.round(lg)))
      return times[i]
    }
    let drag: { x0: number; a: string; moved: boolean } | null = null
    const relX = (e: PointerEvent) => e.clientX - el.getBoundingClientRect().left
    const onDragMove = (e: PointerEvent) => {
      if (!drag) return
      const x = relX(e)
      if (!drag.moved && Math.abs(x - drag.x0) < 4) return
      drag.moved = true
      const b = sessionAt(x)
      if (b) setMeasure({ a: drag.a, b, dragging: true })
    }
    const onDragEnd = () => {
      window.removeEventListener('pointermove', onDragMove)
      window.removeEventListener('pointerup', onDragEnd)
      if (!drag) return
      if (drag.moved) setMeasure((m) => (m ? { ...m, dragging: false } : null))
      else setMeasure(null) // a click, not a drag: clear
      drag = null
    }
    // Capture phase, so the scroll option is set before the chart's own handler sees
    // the press: Shift means "pan", anything else means "measure".
    const onDown = (e: PointerEvent) => {
      chart.applyOptions({ handleScroll: { pressedMouseMove: e.shiftKey } })
      if (e.shiftKey || e.button !== 0 || e.pointerType === 'touch') return
      // Only presses on a pane's canvas: not the price or time axis (those drag to
      // rescale) and not a pane separator (that drags to resize).
      const x = relX(e)
      const y = e.clientY - el.getBoundingClientRect().top
      if ((e.target as HTMLElement | null)?.tagName !== 'CANVAS') return
      if (x > chart.timeScale().width()) return
      if (y > el.clientHeight - chart.timeScale().height()) return
      const a = sessionAt(x)
      if (!a) return
      drag = { x0: x, a, moved: false }
      window.addEventListener('pointermove', onDragMove)
      window.addEventListener('pointerup', onDragEnd)
    }
    el.addEventListener('pointerdown', onDown, true)
    const bumpView = () => setViewTick((n) => n + 1)
    chart.timeScale().subscribeVisibleLogicalRangeChange(bumpView)
    chartRef.current = chart
    bumpView()

    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width
      if (w && w > 0) chart.applyOptions({ width: Math.floor(w) })
      bumpView()
    })
    ro.observe(el)

    return () => {
      ro.disconnect()
      el.removeEventListener('pointerdown', onDown, true)
      onDragEnd()
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(bumpView)
      chart.unsubscribeCrosshairMove(onMove)
      chartRef.current = null
      priceRef.current = null
      volRef.current = null
      chart.remove()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, height, on, hiddenZones, hiddenPats, chartType, volScale, themeTick, extraLines])

  // ------------------------------------------------------------- live candle
  // Today's forming bar from the Kite quote, laid over the EOD series with update().
  // If the EOD panel already has today (after the evening load) the live bar replaces
  // it in place; otherwise it is appended as a new session. Either way the indicators,
  // signals and levels are still yesterday's closed-bar values -- this is a display.
  function applyLive(lb: NonNullable<typeof liveBarRef.current>) {
    const ser = priceRef.current
    if (!ser) return
    const lastT = data.bars[data.bars.length - 1]?.time
    if (lastT && lb.time < lastT) return
    try {
      if (chartKindRef.current === 'line' || chartKindRef.current === 'area') {
        ser.update({ time: lb.time as Time, value: lb.close } as never)
      } else {
        ser.update({ time: lb.time as Time, open: lb.open, high: lb.high, low: lb.low, close: lb.close } as never)
      }
      const v = volRef.current
      if (v && lb.volume) {
        const prevClose = data.bars[data.bars.length - (lastT === lb.time ? 2 : 1)]?.close
        const up = prevClose === undefined || lb.close >= prevClose
        v.update({
          time: lb.time as Time,
          value: volFwd(volScaleRef.current)(lb.volume),
          color: up ? data.colors.up : data.colors.down,
        } as never)
      }
    } catch {
      /* an out-of-order update must not take the chart down */
    }
  }

  useEffect(() => {
    if (!live || live.ltp == null) return
    const day = (live.last_trade_time ?? '').slice(0, 10) || todayIST()
    const lb = {
      time: day,
      open: live.open ?? live.ltp,
      high: live.high ?? live.ltp,
      low: live.low ?? live.ltp,
      close: live.ltp,
      volume: live.volume,
    }
    liveBarRef.current = lb
    applyLive(lb)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live?.ltp, live?.volume, live?.high, live?.low, data])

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

  const pats: ChartPattern[] = data.shapes?.patterns ?? []
  // "Recent" = within the last 10 sessions of the chart, the window the shortlist
  // uses too. Recent deals get a banner, because they are the ones that change what
  // today's volume bar means.
  const recentCut = data.bars[Math.max(0, data.bars.length - 10)]?.time ?? ''
  const recentDeals = (data.deals?.deals ?? []).filter((d) => d.date >= recentCut)
  const lastClose = data.bars[data.bars.length - 1]?.close

  // ------------------------------------------------------------ measure overlay
  // Close-to-close, earlier session to later whichever way the drag went. Today's
  // live bar counts as a session, at its last traded price.
  const mv = (() => {
    void viewTick // re-read pixel positions after every pan, zoom or resize
    const chart = chartRef.current
    const ser = priceRef.current
    if (!measure || !chart || !ser) return null
    const sessions: { time: string; high: number; low: number; close: number }[] = [...data.bars]
    const lb = liveBarRef.current
    if (lb && lb.time > (sessions[sessions.length - 1]?.time ?? '')) sessions.push(lb)
    else if (lb && lb.time === sessions[sessions.length - 1]?.time) sessions[sessions.length - 1] = lb
    const [t1, t2] = measure.a <= measure.b ? [measure.a, measure.b] : [measure.b, measure.a]
    const i1 = sessions.findIndex((s) => s.time === t1)
    const i2 = sessions.findIndex((s) => s.time === t2)
    if (i1 < 0 || i2 < 0) return null
    const s1 = sessions[i1]
    const s2 = sessions[i2]
    let hi = -Infinity
    let lo = Infinity
    let peak = -Infinity
    let maxDd = 0
    for (let i = i1; i <= i2; i++) {
      const s = sessions[i]
      hi = Math.max(hi, s.high)
      lo = Math.min(lo, s.low)
      peak = Math.max(peak, s.close)
      maxDd = Math.min(maxDd, s.close / peak - 1)
    }
    const ts = chart.timeScale()
    const paneW = ts.width()
    const clampX = (x: number | null) => (x === null ? null : Math.min(paneW, Math.max(0, x)))
    const x1 = clampX(ts.timeToCoordinate(t1 as Time))
    const x2 = clampX(ts.timeToCoordinate(t2 as Time))
    if (x1 === null || x2 === null) return null
    const days = Math.round((Date.parse(t2) - Date.parse(t1)) / 86_400_000)
    return {
      t1, t2, s1, s2, x1, x2, paneW,
      paneH: height - ts.height(),
      y1: ser.priceToCoordinate(s1.close),
      y2: ser.priceToCoordinate(s2.close),
      ret: s2.close / s1.close - 1,
      diff: s2.close - s1.close,
      n: i2 - i1,
      days,
      hi, lo, maxDd,
    }
  })()
  const pct = (r: number) => `${r >= 0 ? '+' : ''}${(r * 100).toFixed(2)}%`

  return (
    <div className="chart-wrap">
      {live && live.ltp != null && (
        <div className="livebar">
          <span className={`live__dot${liveData?.market === 'open' ? ' live__dot--pulse' : ''}`} />
          <span className="livebar__label">
            {liveData?.market === 'open' ? 'LIVE' : liveData?.market === 'pre' ? 'PRE-OPEN' : 'LAST'}
          </span>
          <span className="livebar__px">₹ {num(live.ltp)}</span>
          <span className={live.change_pct != null && live.change_pct >= 0 ? 'gain' : 'loss'}>
            {live.change != null && live.change >= 0 ? '+' : ''}
            {num(live.change)} ({live.change_pct != null && live.change_pct >= 0 ? '+' : ''}
            {num(live.change_pct)}%)
          </span>
          <span className="muted">
            O {num(live.open)} · H {num(live.high)} · L {num(live.low)} · Vol {shareCount(live.volume)}
          </span>
          <span className="muted livebar__src">
            Kite{live.last_trade_time ? `, ${live.last_trade_time.slice(11, 16)} IST` : ''}
            {lastClose ? ` · last EOD close ₹ ${num(lastClose)}` : ''}
          </span>
        </div>
      )}

      {recentDeals.length > 0 && (
        <div className="dealbanner" role="status">
          <span className="dealbanner__tag">
            {Array.from(new Set(recentDeals.map((d) => d.kind.toUpperCase()))).join(' + ')} DEAL
            {recentDeals.length > 1 ? 'S' : ''}
          </span>
          <span className="dealbanner__body">
            {recentDeals.slice(0, 4).map((d, i) => (
              <span key={i} className="dealbanner__item">
                <strong>{d.date.slice(5)}</strong>{' '}
                <span className={d.side === 'buy' ? 'gain' : 'loss'}>
                  {d.side === 'buy' ? 'BUY' : 'SELL'}
                </span>{' '}
                {shareCount(d.quantity)} @ ₹{num(d.price)}
                {d.value_cr != null && <> (₹{num(d.value_cr, 1)} cr)</>} · {d.client}
              </span>
            ))}
            {recentDeals.length > 4 && (
              <span className="muted"> +{recentDeals.length - 4} more below</span>
            )}
          </span>
        </div>
      )}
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

          <span className="ctl__label ctl__label--gap">Vol scale</span>
          <div className="seg">
            {VOL_SCALES.map((t) => (
              <button
                key={t.key}
                type="button"
                className={`seg__btn${volScale === t.key ? ' seg__btn--on' : ''}`}
                onClick={() => setVolScale(t.key)}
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
          {on.has('patterns') && pats.length > 0 && <span className="ctl__sep" />}
          {on.has('patterns') &&
            pats.map((pt) => (
              <button
                key={`p${pt.id}`}
                type="button"
                className={`chip chip--lvl${hiddenPats.has(pt.id) ? '' : ' chip--on'}`}
                onClick={() => togglePat(pt.id)}
                title={`${pt.label}, ${pt.state}${pt.direction ? `, broke ${pt.direction}` : ''} (${pt.from} to ${pt.to})`}
              >
                {PATTERN_SHORT[pt.name] ?? pt.label} {STATE_GLYPH[pt.state] ?? ''}
              </button>
            ))}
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
                  `${num(z.lo, 2)}–${num(z.hi, 2)}, ${z.touches} touches, ` +
                  `${Math.abs(z.dist_atr).toFixed(1)} ATR away, last touched ${z.last_touch}`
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
            Adjusted prices, hover for values, drag across the chart to measure the return
            between two sessions (Shift+drag to pan), click chips to add or remove indicators
          </span>
        )}
      </div>
      <div className="chart-stage">
        <div ref={containerRef} className="chart-host" />
        {mv && (
          <div className="measure" aria-hidden={mv.n === 0}>
            <div
              className={`measure__band ${mv.ret >= 0 ? 'measure__band--up' : 'measure__band--down'}`}
              style={{
                left: Math.min(mv.x1, mv.x2),
                width: Math.max(1, Math.abs(mv.x2 - mv.x1)),
                height: mv.paneH,
              }}
            />
            {mv.y1 !== null && mv.y2 !== null && (
              <svg className="measure__svg" width={mv.paneW} height={mv.paneH}>
                <line
                  x1={mv.x1} y1={mv.y1} x2={mv.x2} y2={mv.y2}
                  className={mv.ret >= 0 ? 'measure__line--up' : 'measure__line--down'}
                />
                <circle cx={mv.x1} cy={mv.y1} r={3.5} className="measure__dot" />
                <circle cx={mv.x2} cy={mv.y2} r={3.5} className="measure__dot" />
              </svg>
            )}
            {mv.n > 0 && (
              <div
                className="measure__box"
                role="status"
                style={{
                  left: Math.max(4, Math.min((mv.x1 + mv.x2) / 2 - 115, mv.paneW - 234)),
                }}
              >
                <div className="measure__ret">
                  <b className={mv.ret >= 0 ? 'gain' : 'loss'}>{pct(mv.ret)}</b>
                  <span className={mv.ret >= 0 ? 'gain' : 'loss'}>
                    {mv.diff >= 0 ? '+' : '−'}₹{num(Math.abs(mv.diff))}
                  </span>
                </div>
                <div className="measure__dates">
                  {mv.t1} → {mv.t2}
                </div>
                <div className="charttip__grid">
                  <span>Close</span>
                  <b>{num(mv.s1.close)} → {num(mv.s2.close)}</b>
                  <span>Sessions</span>
                  <b>{mv.n} ({mv.days} days)</b>
                  <span>High / low</span>
                  <b>{num(mv.hi)} / {num(mv.lo)}</b>
                  <span>Max drawdown</span>
                  <b className={mv.maxDd < 0 ? 'loss' : ''}>{pct(mv.maxDd)}</b>
                </div>
                {!measure?.dragging && (
                  <div className="measure__hint">click or Esc to clear</div>
                )}
              </div>
            )}
          </div>
        )}
        {tip && (tip.bar || tip.vol) && !measure?.dragging && (
          <div
            className="charttip"
            style={{
              left:
                tip.x > (containerRef.current?.clientWidth ?? 800) - 280
                  ? tip.x - 250
                  : tip.x + 18,
              top: Math.max(4, Math.min(tip.y - 20, height - 230)),
            }}
          >
            <div className="charttip__date">
              {tip.time}
              {tip.live && <span className="charttip__live">live</span>}
            </div>
            {tip.bar && (
              <div className="charttip__grid">
                <span>Open</span><b>{num(tip.bar.open)}</b>
                <span>High</span><b>{num(tip.bar.high)}</b>
                <span>Low</span><b>{num(tip.bar.low)}</b>
                <span>Close</span><b>{num(tip.bar.close)}</b>
              </div>
            )}
            {tip.vol && (
              <div className="charttip__grid charttip__grid--vol">
                <span>Volume</span>
                <b>{tip.vol.value.toLocaleString('en-IN')}</b>
                <span>vs 20d median</span>
                <b className={tip.vol.spike ? 'warn' : ''}>
                  {tip.vol.ratio != null ? `${tip.vol.ratio.toFixed(2)}×` : '—'}
                </b>
                <span>Day</span>
                <b className={tip.vol.dir === 'up' ? 'gain' : 'loss'}>
                  {tip.vol.chg_pct != null
                    ? `${tip.vol.chg_pct >= 0 ? '+' : ''}${tip.vol.chg_pct.toFixed(2)}%`
                    : tip.vol.dir}
                </b>
                {tip.vol.deliv_pct != null && (
                  <>
                    <span>Delivery</span>
                    <b>{tip.vol.deliv_pct.toFixed(1)}%</b>
                  </>
                )}
                {tip.vol.turnover != null && (
                  <>
                    <span>{tip.vol.turnover_is_nse ? 'Turnover (NSE)' : 'Turnover (est.)'}</span>
                    <b>{crore(tip.vol.turnover)}</b>
                  </>
                )}
              </div>
            )}
            {tip.opt && (
              <div className="charttip__grid charttip__grid--vol">
                {tip.opt.atm_iv !== null && (
                  <>
                    <span>ATM IV</span>
                    <b>
                      {(100 * tip.opt.atm_iv).toFixed(1)}%
                      {tip.opt.iv_pctile !== null ? ` · ${Math.round(100 * tip.opt.iv_pctile)}th` : ''}
                    </b>
                  </>
                )}
                {tip.opt.move_1d_pct !== null && (
                  <>
                    <span>1-day σ</span>
                    <b>{(100 * tip.opt.move_1d_pct).toFixed(2)}%</b>
                  </>
                )}
                {tip.opt.buildup && (
                  <>
                    <span>Futures OI</span>
                    <b>
                      {BU_LABEL[tip.opt.buildup] ?? tip.opt.buildup}
                      {tip.opt.fut_oi_chg_pct !== null
                        ? ` ${tip.opt.fut_oi_chg_pct >= 0 ? '+' : ''}${(100 * tip.opt.fut_oi_chg_pct).toFixed(1)}%`
                        : ''}
                    </b>
                  </>
                )}
                {tip.opt.put_wall !== null && tip.opt.call_wall !== null && (
                  <>
                    <span>Walls / pain</span>
                    <b>{num(tip.opt.put_wall, 0)} / {num(tip.opt.call_wall, 0)} · {tip.opt.max_pain !== null ? num(tip.opt.max_pain, 0) : '—'}</b>
                  </>
                )}
                {tip.opt.pcr_oi !== null && (
                  <>
                    <span>PCR · skew</span>
                    <b>{num(tip.opt.pcr_oi, 2)} · {tip.opt.rr25 !== null ? `${tip.opt.rr25 > 0 ? '+' : ''}${(100 * tip.opt.rr25).toFixed(1)}` : '—'}</b>
                  </>
                )}
                {tip.opt.event_flag && (
                  <>
                    <span>Event priced</span>
                    <b className="warn">
                      ±{tip.opt.event_move_pct !== null ? (100 * tip.opt.event_move_pct).toFixed(1) : '?'}%{' '}
                      {tip.opt.event_window === 'near' ? 'before' : 'after'} {tip.opt.near_expiry ?? 'expiry'}
                    </b>
                  </>
                )}
              </div>
            )}
            {tip.deal && (
              <div className="charttip__deal">
                <b>{tip.deal.kinds.map((k) => k.toUpperCase()).join(' + ')} deal</b>{' '}
                {tip.deal.buy_qty > 0 && (
                  <span className="gain">bought {shareCount(tip.deal.buy_qty)} (₹{num(tip.deal.buy_cr, 1)} cr) </span>
                )}
                {tip.deal.sell_qty > 0 && (
                  <span className="loss">sold {shareCount(tip.deal.sell_qty)} (₹{num(tip.deal.sell_cr, 1)} cr)</span>
                )}
                <div className="muted">
                  {(data.deals?.deals ?? [])
                    .filter((d) => d.date === tip.time)
                    .slice(0, 4)
                    .map((d) => `${d.side === 'buy' ? 'B' : 'S'} ${d.client}`)
                    .join(' · ')}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* WHAT THE VOLUME COLOURS MEAN, stated where the pane is read. */}
      {on.has('volume') && (
        <div className="volkey">
          <span className="volkey__title">Volume</span>
          <span><i className="volkey__sw" style={{ background: data.colors.up }} />green: closed up on the day</span>
          <span><i className="volkey__sw" style={{ background: data.colors.down }} />red: closed down</span>
          <span>
            <i className="volkey__sw" style={{ background: 'var(--chart-vol-clipped)' }} />
            amber: spike, at least {data.meta.volume_spike_mult ?? 4}× its 20-day median
            {data.meta.volume_spikes ? ` (${data.meta.volume_spikes} here)` : ''}
          </span>
          <span><i className="volkey__line" />dashed: 20-day median</span>
          <span><b className="volkey__arrow" style={{ color: 'var(--chart-deal-both)' }}>▼</b>bulk / block deal (green buy, red sell, blue both sides)</span>
          {data.meta.deliv_pct_20d != null && (
            <span>delivery {data.meta.deliv_pct_20d}% (20-session avg, NSE)</span>
          )}
          <span className="muted">
            {volScale === 'sqrt' ? '√ scale' : volScale === 'log' ? 'log scale' : 'linear scale'}, hover any bar for exact numbers
          </span>
        </div>
      )}

      {/* What was found, in words. A line on a chart says "there is a shape here";
          it cannot say the break came on 3.9x median volume, or that this double top
          was invalidated a session ago. Those are the facts that decide whether the
          drawing matters. */}
      {on.has('patterns') && (data.shapes?.patterns?.length ?? 0) > 0 && (
        <div className="pats">
          <div className="pats__head">
            <span className="pats__title">Patterns</span>
            <span className="pats__sub">
              {data.shapes?.found} found over {data.shapes?.lookback_sessions} sessions,{' '}
              {data.shapes?.aged_out} resolved too long ago to matter
              {data.shapes?.suppressed ? `, ${data.shapes.suppressed} overlapping a stronger shape` : ''}, dropped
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
                  {pt.direction && <>, broke {pt.direction}</>}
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

      {/* Every deal in the window, newest first. The marks above the volume bars say
          THAT a deal happened; this says who, how many and at what price. */}
      {(data.deals?.deals?.length ?? 0) > 0 && (
        <div className="deals">
          <div className="pats__head">
            <span className="pats__title">Bulk &amp; block deals</span>
            <span className="pats__sub">
              {data.deals!.deals.length} deal(s) on {data.deals!.days.length} session(s) in this window, from the NSE daily deals files
            </span>
          </div>
          <div className="table-wrap deals__wrap">
            <table className="deals__table">
              <thead>
                <tr>
                  <th>Date</th><th>Type</th><th>Side</th><th>Client</th>
                  <th className="num">Quantity</th><th className="num">Price</th><th className="num">Value</th>
                </tr>
              </thead>
              <tbody>
                {data.deals!.deals.slice(0, 60).map((d, i) => (
                  <tr key={i}>
                    <td>{d.date}</td>
                    <td><span className={`tag tag--${d.kind === 'block' ? 'warn' : 'on'}`}>{d.kind}</span></td>
                    <td className={d.side === 'buy' ? 'gain' : 'loss'}>{d.side}</td>
                    <td>{d.client}</td>
                    <td className="num">{d.quantity?.toLocaleString('en-IN') ?? '—'}</td>
                    <td className="num">{num(d.price)}</td>
                    <td className="num">{d.value_cr != null ? `₹ ${num(d.value_cr, 2)} cr` : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {/* THE EXCHANGE'S CORPORATE ACTIONS, from the NSE pipeline feed: what went ex in
          this window and anything announced but not yet ex. The circles on the chart
          mark the price-affecting ones; this says what each was. */}
      {(data.corporate_actions?.events?.length ?? 0) > 0 && (
        <div className="deals">
          <div className="pats__head">
            <span className="pats__title">Corporate actions</span>
            <span className="pats__sub">
              {data.corporate_actions!.events.filter((e) => e.upcoming).length > 0 && (
                <strong className="warn">
                  {data.corporate_actions!.events.filter((e) => e.upcoming).length} upcoming ·{' '}
                </strong>
              )}
              {data.corporate_actions!.events.length} event(s), NSE corporate-action feed. Prices are
              Kite-adjusted; dividends are not adjusted out.
            </span>
          </div>
          <div className="table-wrap deals__wrap">
            <table className="deals__table">
              <thead>
                <tr>
                  <th>Ex-date</th><th>Record</th><th>Action</th><th>Details</th>
                </tr>
              </thead>
              <tbody>
                {[...data.corporate_actions!.events].reverse().map((e, i) => (
                  <tr key={i} className={e.upcoming ? 'ca--upcoming' : ''}>
                    <td>
                      {e.ex_date}
                      {e.upcoming && <span className="tag tag--warn">upcoming</span>}
                    </td>
                    <td className="muted">{e.record_date ?? '—'}</td>
                    <td>
                      <span className={`tag tag--${e.price_event ? 'warn' : 'on'}`}>{e.label}</span>
                    </td>
                    <td className="muted">{e.purpose}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {data.corporate_actions && !data.corporate_actions.available && (
        <div className="chart-note muted">
          Corporate actions unavailable: the NSE pipeline's tables are not in this database.
        </div>
      )}

      {(() => {
        // Deals newer than the last EOD bar have no volume bar to sit on (the panel
        // lags the deals feed). They are in the banner and the table; say so, rather
        // than letting a missing mark read as "no deal".
        const lastT = data.bars[data.bars.length - 1]?.time ?? ''
        const after = (data.deals?.days ?? []).filter((d) => d.date > lastT)
        return after.length > 0 ? (
          <div className="chart-note">
            {after.length} deal session{after.length === 1 ? '' : 's'} (
            {after.map((d) => d.date).join(', ')}) fall after the last end-of-day bar ({lastT}),
            so {after.length === 1 ? 'it is' : 'they are'} listed above and below rather than marked on the volume pane.
          </div>
        ) : null
      })()}
      {data.deals && !data.deals.available && (
        <div className="chart-note muted">Bulk/block deals unavailable: {data.deals.reason}</div>
      )}
    </div>
  )
}

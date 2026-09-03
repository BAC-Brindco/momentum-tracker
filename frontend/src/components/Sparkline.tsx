import { useMemo } from 'react'
import type { Spark } from '../lib/api'
import { num, pct } from '../lib/format'

// Inline SVG, no charting library.
//
// WHY NOT lightweight-charts
// Eleven rows would mean eleven chart instances, each with its own canvas, resize
// observer and time scale, to draw eleven 84-pixel lines. A polyline is two dozen
// lines of code and costs nothing.
//
// EACH SPARKLINE IS SCALED TO ITS OWN MIN/MAX
// Candidate prices span two orders of magnitude on any given day (Rs 39 to
// Rs 2,554), so a shared scale would flatten every cheap stock into a straight line
// at the bottom. That means the sparkline shows SHAPE ONLY -- it is deliberately not
// comparable in height between rows, and the % change label is what carries the
// magnitude. The tooltip states the real closes so the shape is never the only
// information.
//
// COLOUR IS THE NET CHANGE OVER THE WINDOW, not the last bar. A name that rose 40%
// and ticked down today is still an uptrend, and colouring by the final bar would
// call it red.

const W = 84
const H = 26
const PAD = 2

export default function Sparkline({ spark }: { spark: Spark | null | undefined }) {
  const geom = useMemo(() => {
    if (!spark || spark.closes.length < 2) return null
    const v = spark.closes
    const lo = Math.min(...v)
    const hi = Math.max(...v)
    // A perfectly flat series has zero range; span 1 keeps the divide safe and
    // draws it as a mid-height straight line, which is the truth.
    const span = hi - lo || 1
    const innerW = W - PAD * 2
    const innerH = H - PAD * 2

    const pts = v.map((y, i) => {
      const x = PAD + (i / (v.length - 1)) * innerW
      const yy = PAD + innerH - ((y - lo) / span) * innerH
      return [x, yy] as const
    })

    return {
      line: pts.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' '),
      // Closing the shape back along the baseline gives a subtle fill without a
      // second data pass.
      area:
        `${PAD},${H - PAD} ` +
        pts.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ') +
        ` ${W - PAD},${H - PAD}`,
      last: pts[pts.length - 1],
    }
  }, [spark])

  if (!spark || !geom) {
    // No series is not zero. A dash says "not available" rather than drawing a flat
    // line that would read as "no movement".
    return <span className="spark spark--none" title="No price history in the window">—</span>
  }

  const up = (spark.change_pct ?? 0) >= 0
  const id = `sparkfill-${up ? 'up' : 'dn'}`

  return (
    <span
      className={`spark spark--${up ? 'up' : 'dn'}`}
      title={`${spark.sessions} sessions, ${spark.from} to ${spark.to}\n₹${num(
        spark.first,
        2,
      )} → ₹${num(spark.last, 2)}  (${pct((spark.change_pct ?? 0) / 100, 1, true)})`}
    >
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} aria-hidden focusable="false">
        <defs>
          <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" className="spark__stop-a" />
            <stop offset="100%" className="spark__stop-b" />
          </linearGradient>
        </defs>
        <polygon className="spark__area" points={geom.area} fill={`url(#${id})`} />
        <polyline className="spark__line" points={geom.line} />
        <circle className="spark__dot" cx={geom.last[0]} cy={geom.last[1]} r={2} />
      </svg>
      <span className="spark__pct">{pct((spark.change_pct ?? 0) / 100, 0, true)}</span>
    </span>
  )
}

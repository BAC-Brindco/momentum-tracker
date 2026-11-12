/** Theme state, and the bridge from CSS tokens to the chart canvas.
 *
 * WHY A BRIDGE IS NEEDED AT ALL
 * A <canvas> cannot resolve a CSS variable. Lightweight Charts takes colours as
 * strings, so without this the chart would carry its own hardcoded palette -- which
 * is exactly what it did, and why its greens and greys were tuned for a dark
 * background and became unreadable the moment a light theme existed.
 *
 * So the chart's colours live in index.css with every other token, and this reads
 * them off the document at render time. One source of truth, and a token change
 * moves the UI and the chart together instead of leaving them to drift.
 */

export type Theme = 'dark' | 'light'

const STORAGE_KEY = 'mt.theme'

/** The theme to start in: an explicit past choice, else the OS preference.
 *
 * Order matters. Someone who has picked light here should get light on a machine set
 * to dark, because the last thing they told THIS app is more specific than a
 * system-wide default. Absent a choice, the OS preference is the better guess than
 * any hardcoded default.
 */
export function initialTheme(): Theme {
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved === 'dark' || saved === 'light') return saved
  } catch {
    /* Private mode, or storage disabled. Fall through to the OS preference; a theme
       that cannot be remembered is a smaller problem than a page that cannot load. */
  }
  try {
    if (window.matchMedia('(prefers-color-scheme: light)').matches) return 'light'
  } catch {
    /* no matchMedia: ancient browser, take the default */
  }
  return 'dark'
}

export function applyTheme(theme: Theme): void {
  document.documentElement.setAttribute('data-theme', theme)
  // Tells the browser to render form controls, scrollbars and the like to match,
  // which is the difference between a themed app and a themed app with a white
  // scrollbar down the side of it.
  document.documentElement.style.colorScheme = theme
  try {
    localStorage.setItem(STORAGE_KEY, theme)
  } catch {
    /* not fatal; the theme simply will not survive a reload */
  }
}

/** Whether the viewer has asked their OS for less movement.
 *
 * Checked in JS as well as CSS because GSAP timelines are not CSS transitions and
 * are not covered by the media query -- they have to opt out themselves.
 */
export function prefersReducedMotion(): boolean {
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches
  } catch {
    return false
  }
}

function cssVar(name: string, fallback: string): string {
  try {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
    return v || fallback
  } catch {
    return fallback
  }
}

export interface ChartPalette {
  bg: string
  grid: string
  border: string
  text: string
  up: string
  down: string
  line: string
  sma5: string
  sma10: string
  sma20: string
  sma100: string
  sma200: string
  donch: string
  guide: string
  volMedian: string
  volClipped: string
  dealBoth: string
  srSupport: string
  srResist: string
  trendSupport: string
  trendResist: string
  pattern: string
  entry: string
  stop: string
  high52: string
  // Options overlays: the put wall below, the call wall above, max pain, the
  // expected-move cone, and the four build-up quadrants for markers and the OI pane.
  oiPut: string
  oiCall: string
  maxPain: string
  cone: string
  ivLine: string
  rvLine: string
  buLong: string
  buShort: string
  buCover: string
  buUnwind: string
  event: string
}

/** Every colour the chart draws with, resolved from the current theme's tokens.
 *
 * Fallbacks are the dark values: if a token is ever renamed the chart degrades to a
 * readable dark chart rather than to a canvas of empty strings, which Lightweight
 * Charts renders as black on black.
 */
export function chartPalette(): ChartPalette {
  return {
    bg: cssVar('--chart-bg', '#12161F'),
    grid: cssVar('--chart-grid', 'rgba(255,255,255,0.045)'),
    border: cssVar('--chart-border', '#232A36'),
    text: cssVar('--chart-text', '#9AA4B5'),
    up: cssVar('--chart-up', '#2FBE84'),
    down: cssVar('--chart-down', '#FF6259'),
    line: cssVar('--chart-line', '#5B8DFF'),
    sma5: cssVar('--chart-sma5', '#B58FDB'),
    sma10: cssVar('--chart-sma10', '#6FB7D9'),
    sma20: cssVar('--chart-sma20', '#5B8DFF'),
    sma100: cssVar('--chart-sma100', '#C792EA'),
    sma200: cssVar('--chart-sma200', '#E8A93B'),
    donch: cssVar('--chart-donch', '#4FD1C5'),
    guide: cssVar('--chart-guide', '#333C4C'),
    volMedian: cssVar('--chart-vol-median', '#9AA4B5'),
    volClipped: cssVar('--chart-vol-clipped', '#E8A93B'),
    dealBoth: cssVar('--chart-deal-both', '#3B6FD6'),
    srSupport: cssVar('--chart-sr-support', '#4C8C7B'),
    srResist: cssVar('--chart-sr-resist', '#9C6B7A'),
    trendSupport: cssVar('--chart-trend-support', '#3E7F9C'),
    trendResist: cssVar('--chart-trend-resist', '#9C7A3E'),
    pattern: cssVar('--chart-pattern', '#7E6BA8'),
    entry: cssVar('--chart-entry', '#5B8DFF'),
    stop: cssVar('--chart-stop', '#FF6259'),
    high52: cssVar('--chart-high52', '#E8A93B'),
    oiPut: cssVar('--chart-oi-put', '#5FA394'),
    oiCall: cssVar('--chart-oi-call', '#C97A8A'),
    maxPain: cssVar('--chart-max-pain', '#8FA3B8'),
    cone: cssVar('--chart-cone', '#B79457'),
    ivLine: cssVar('--chart-iv', '#C792EA'),
    rvLine: cssVar('--chart-rv', '#8FA3B8'),
    buLong: cssVar('--chart-bu-long', '#2FBE84'),
    buShort: cssVar('--chart-bu-short', '#FF6259'),
    buCover: cssVar('--chart-bu-cover', '#E8A93B'),
    buUnwind: cssVar('--chart-bu-unwind', '#8FA3B8'),
    event: cssVar('--chart-event', '#E8A93B'),
  }
}

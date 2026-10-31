// Minimal inline-SVG icon set. No icon-library dependency -- every glyph here is a
// hand-drawn path so the bundle does not gain a new package for what amounts to a
// dozen 24x24 outlines. Stroke uses currentColor so icons inherit their context's
// colour (sidebar link, KPI card accent, etc.) automatically.

import type { SVGProps } from 'react'

function Svg(props: SVGProps<SVGSVGElement>) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="18"
      height="18"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...props}
    />
  )
}

export function IconDashboard(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <rect x="3.5" y="3.5" width="7" height="8" rx="1.2" />
      <rect x="13.5" y="3.5" width="7" height="5" rx="1.2" />
      <rect x="13.5" y="11.5" width="7" height="9" rx="1.2" />
      <rect x="3.5" y="14.5" width="7" height="6" rx="1.2" />
    </Svg>
  )
}

export function IconSectors(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <path d="M4 20V10" />
      <path d="M10 20V4" />
      <path d="M16 20v-7" />
      <path d="M20 20v-3" />
    </Svg>
  )
}

export function IconList(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <circle cx="4.5" cy="6" r="1" fill="currentColor" stroke="none" />
      <circle cx="4.5" cy="12" r="1" fill="currentColor" stroke="none" />
      <circle cx="4.5" cy="18" r="1" fill="currentColor" stroke="none" />
      <path d="M9 6h11" />
      <path d="M9 12h11" />
      <path d="M9 18h11" />
    </Svg>
  )
}

export function IconGuide(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <path d="M4 5.5C4 4.7 4.7 4 5.5 4H12v16H5.5A1.5 1.5 0 0 1 4 18.5z" />
      <path d="M20 5.5C20 4.7 19.3 4 18.5 4H12v16h6.5a1.5 1.5 0 0 0 1.5-1.5z" />
    </Svg>
  )
}

export function IconHealth(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <path d="M3 12h4l2 7 4-14 2 7h6" />
    </Svg>
  )
}

export function IconExternal(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props} width="12" height="12" strokeWidth={2}>
      <path d="M7 17 17 7" />
      <path d="M9 7h8v8" />
    </Svg>
  )
}

export function IconTrend(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <path d="M3 16 9.5 9.5 13.5 13.5 21 6" />
      <path d="M15 6h6v6" />
    </Svg>
  )
}

/** Two opposing arrows: the paired legs of a spread trade (arbitrage). */
export function IconArb(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <path d="M4 8h14" />
      <path d="M15 5l3 3-3 3" />
      <path d="M20 16H6" />
      <path d="M9 13l-3 3 3 3" />
    </Svg>
  )
}

export function IconBars(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <rect x="4" y="12" width="4" height="8" rx="0.8" />
      <rect x="10" y="7" width="4" height="13" rx="0.8" />
      <rect x="16" y="3" width="4" height="17" rx="0.8" />
    </Svg>
  )
}

export function IconGauge(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <path d="M4 15a8 8 0 1 1 16 0" />
      <path d="M12 15 16 9" />
      <circle cx="12" cy="15" r="1.1" fill="currentColor" stroke="none" />
    </Svg>
  )
}

export function IconPulse(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <path d="M3 12h3.5l2-6 4 12 2-9 1.5 3H21" />
    </Svg>
  )
}

export function IconHeat(props: SVGProps<SVGSVGElement>) {
  return (
    <Svg {...props}>
      <path d="M12 3c1.2 2.2-.6 3.4-1 5.2-.4 1.8.6 2.8 1.6 2.8 1.4 0 2-1.4 1.8-2.6 2 1.4 3.6 4 3.6 6.6a6 6 0 1 1-12 0c0-3 1.6-4.8 3.2-6.6-.4 1.6 0 2.6 1 2.6.8 0 1.4-.8 1-2C10.6 7.4 10.6 5 12 3Z" />
    </Svg>
  )
}

// Theme toggle. Stroke-only like the rest of the set, so the icon inherits colour
// from the button rather than carrying its own.
export function IconSun({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor"
         strokeWidth="1.7" strokeLinecap="round" aria-hidden>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4" />
    </svg>
  )
}

export function IconMoon({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor"
         strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a6.8 6.8 0 0 0 10.5 10.5Z" />
    </svg>
  )
}

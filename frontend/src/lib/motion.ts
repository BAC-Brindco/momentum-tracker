/** The motion system. GSAP, driven by the same tokens as the CSS.
 *
 * WHAT MOTION IS FOR HERE, AND WHAT IT IS NOT FOR
 * This is a tool someone opens twenty times a trading day to decide whether to risk
 * money. Motion that delights on the first view is friction on the twentieth, so
 * every animation in this file has to earn its place by doing one of three jobs:
 *
 *   ORIENT      a stagger on a list tells you it is a list, and in what order, before
 *               you have read a word of it
 *   DIRECT      a value that counts up pulls the eye to the number that changed
 *   REASSURE    a panel that fades in rather than appearing says the data arrived,
 *               which a jump-cut cannot
 *
 * Anything that is merely pretty is not here. No parallax, no scroll-jacking, no
 * entrance on every scroll -- a shortlist that re-animates every time you scroll past
 * it is a shortlist you cannot read.
 *
 * DURATIONS COME FROM CSS, NOT FROM THIS FILE
 * The same --dur-* and --ease-* tokens that drive CSS transitions drive these
 * timelines. Without that, the app would accelerate one way in CSS and another in JS
 * and feel like two applications stitched together.
 *
 * REDUCED MOTION IS AN EXIT, NOT A SETTING
 * Every helper checks prefersReducedMotion() and, if set, applies the END state
 * immediately. Not a faster animation -- none. The element must still end up visible:
 * the failure mode of animating opacity is that a viewer who opted out gets a blank
 * page, which is far worse than an animation they did not want.
 */

import { gsap } from 'gsap'

import { prefersReducedMotion } from './theme'

function tokenSeconds(name: string, fallback: number): number {
  try {
    const raw = getComputedStyle(document.documentElement)
      .getPropertyValue(name)
      .trim()
    if (!raw) return fallback
    if (raw.endsWith('ms')) return parseFloat(raw) / 1000
    if (raw.endsWith('s')) return parseFloat(raw)
    return fallback
  } catch {
    return fallback
  }
}

/** Durations, read from the design tokens so CSS and GSAP cannot drift apart. */
export function durations() {
  return {
    instant: tokenSeconds('--dur-instant', 0.09),
    fast: tokenSeconds('--dur-fast', 0.16),
    base: tokenSeconds('--dur-base', 0.24),
    slow: tokenSeconds('--dur-slow', 0.4),
  }
}

// GSAP's own easing names matching the CSS cubic-beziers. Kept as literals rather
// than parsed out of the token, because CustomEase is a plugin and "power2.out" is
// within a rounding error of the cubic-bezier(0.22, 1, 0.36, 1) the CSS uses.
export const EASE_OUT = 'power2.out'
export const EASE_IN_OUT = 'power2.inOut'
export const EASE_SPRING = 'back.out(1.4)'

export const reduced = prefersReducedMotion

/** Fade-and-rise a set of elements in sequence.
 *
 * The stagger is the information: it says "these are a list, read them in this
 * order". 40ms is deliberately below the threshold where it reads as waiting and
 * above the one where it reads as simultaneous.
 */
export function revealStagger(
  targets: Element[] | NodeListOf<Element> | string,
  opts: { y?: number; stagger?: number; delay?: number } = {},
): gsap.core.Tween | null {
  const els = gsap.utils.toArray<Element>(targets)
  if (!els.length) return null

  // Opted out: put them in their final state and stop. NOT a quick animation -- an
  // element left at opacity 0 because someone disabled motion is an invisible app.
  if (reduced()) {
    gsap.set(els, { opacity: 1, y: 0, clearProps: 'transform' })
    return null
  }

  const d = durations()
  return gsap.fromTo(
    els,
    { opacity: 0, y: opts.y ?? 8 },
    {
      opacity: 1,
      y: 0,
      duration: d.base,
      ease: EASE_OUT,
      stagger: opts.stagger ?? 0.04,
      delay: opts.delay ?? 0,
      clearProps: 'transform',
    },
  )
}

/** Count a number up to its value.
 *
 * Only for the one or two figures a view is actually about -- the regime multiplier,
 * prospective heat. Animating every number on a dense screen turns a dashboard into
 * a slot machine, and a price that rolls is a price you cannot read.
 *
 * `format` keeps the count in the same notation as the final value, so it never
 * flickers between "1234.5" and "₹1,234.50".
 */
export function countUp(
  el: HTMLElement,
  to: number,
  format: (n: number) => string,
  opts: { from?: number; duration?: number } = {},
): gsap.core.Tween | null {
  if (reduced()) {
    el.textContent = format(to)
    return null
  }
  const state = { n: opts.from ?? 0 }
  return gsap.to(state, {
    n: to,
    duration: opts.duration ?? durations().slow,
    ease: EASE_OUT,
    onUpdate: () => {
      el.textContent = format(state.n)
    },
    onComplete: () => {
      // Land on the exact value. Easing leaves a float a hair short, and a heat
      // figure reading 5.99% when it is 6.00% is a rounding error with consequences.
      el.textContent = format(to)
    },
  })
}

/** Expand or collapse a region by its measured height.
 *
 * height:auto cannot be animated, and the usual workaround -- a fixed max-height --
 * either clips tall content or adds dead time to short content because the duration
 * is spent travelling through empty space. Measuring first costs one layout read and
 * is correct at any height.
 */
export function expand(el: HTMLElement, open: boolean): gsap.core.Tween | null {
  if (reduced()) {
    gsap.set(el, { height: open ? 'auto' : 0, opacity: open ? 1 : 0 })
    return null
  }
  const d = durations()
  if (open) {
    return gsap.fromTo(
      el,
      { height: 0, opacity: 0 },
      { height: 'auto', opacity: 1, duration: d.base, ease: EASE_OUT },
    )
  }
  return gsap.to(el, { height: 0, opacity: 0, duration: d.fast, ease: EASE_IN_OUT })
}

/** A brief highlight wash over an element that has just changed.
 *
 * For values that update under the viewer rather than on load -- the point is to say
 * "this one moved", which a silent re-render cannot. Uses backgroundColor rather than
 * a transform so it does not disturb the layout of a table row.
 */
export function flash(el: HTMLElement, color: string): gsap.core.Tween | null {
  if (reduced()) return null
  return gsap.fromTo(
    el,
    { backgroundColor: color },
    {
      backgroundColor: 'rgba(0,0,0,0)',
      duration: durations().slow * 2,
      ease: EASE_OUT,
      clearProps: 'backgroundColor',
    },
  )
}

/** Kill every tween on these elements and leave them in their final state.
 *
 * React unmounts mid-timeline constantly -- a route change during a stagger is
 * normal. Without this, GSAP keeps tweening detached nodes, and on remount the new
 * ones inherit half-finished inline styles.
 */
export function settle(targets: Element[] | NodeListOf<Element> | string): void {
  const els = gsap.utils.toArray<Element>(targets)
  if (!els.length) return
  gsap.killTweensOf(els)
  gsap.set(els, { opacity: 1, y: 0, clearProps: 'transform' })
}

export { gsap }

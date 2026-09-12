# The design system

Everything visual in this app resolves to a token in `frontend/src/index.css`. No rule
outside that block contains a raw colour, radius or duration — and a test fails if one
ever does.

This document is the argument behind those tokens. The code is the specification.

---

## Two layers, and why the separation is the whole point

```
PRIMITIVES   --c-slate-900, --c-blue-500      named for what they ARE
SEMANTICS    --card, --ink, --navy, --good    named for the JOB they do
```

Only semantics appear in rules. Primitives exist so the semantic layer can be
redefined per theme without touching a single one of the ~400 `var()` calls in the
rest of the file — which is exactly what `[data-theme='light']` does.

The separation is also what makes the palette arguable: every decision is in one
block, in one place, and you can read it in a minute.

---

## Colour means something

The rule that has survived every redesign of this app: **colour is reserved for
state.** Regime, gain/loss, breach, pattern outcome. Chrome is greyscale plus one
accent.

That is why a green number here is worth noticing. An interface that colours its
borders, its headings and its buttons has no colour left to say *this one matters*.

State colour is also never the *only* cue. A loss is red **and** carries a minus sign
**and** sits where the sort put it. A pattern's state is a word, a left-edge colour
and a position in the list. Roughly 8% of men cannot separate red from green by hue,
and a chart whose entire job is which way a bar went cannot depend on it.

---

## Contrast is tested, not eyeballed

`tests/test_design_tokens.py` parses the token block, resolves the `var()`
indirection, and computes WCAG 2.1 contrast ratios for every text-on-surface pair in
**both** themes:

| Pair class | Threshold |
|---|---|
| Body text on any surface | 4.5:1 |
| Secondary text, state colours, chart ink | 3.0:1 |

A token change that drops a pair below its threshold **fails the suite**. This is the
one part of a UI where "looks fine on my monitor" is both the usual standard of proof
and worthless: nobody can tell by looking which side of 4.5:1 a mid-grey on near-black
falls on.

The suite also checks that up/down candle colours differ in **luminance**, not just
hue — otherwise the two merge into one texture for a red-green deficiency.

Two structural tests back it up:

* **`test_light_overrides_every_colour_the_dark_theme_defines`** — a token defined in
  `:root` but forgotten in light is the classic theming bug: it inherits the dark
  value and produces near-black text on near-black.
* **`test_no_raw_colour_survives_outside_the_token_block`** — a literal cannot follow
  the theme and is invisible to the contrast tests. It caught 14 real leaks when
  first written, including a whole second chart canvas.

---

## Both themes are first-class

**Dark is the default** — this is an end-of-day tool, usually read beside other dark
terminals, and the charts were tuned on it.

**Light is not a courtesy.** It is the better theme in a bright room, and for anyone
printing or sharing a screenshot. Every token is chosen so the two are equally
legible rather than one being a tinted afterthought — which is why the light theme
darkens the accent two steps and pulls every state colour down a ramp. `#35C48D` is
beautiful on black and illegible on white; the contrast test refuses it.

The choice persists in `localStorage`, falls back to the OS `prefers-color-scheme`,
and is applied **before React mounts** (`main.tsx`) so there is no flash of the wrong
theme on load.

### Canvas is the hard part

A `<canvas>` cannot resolve a CSS variable. Lightweight Charts takes colour strings,
so without a bridge each chart carries its own palette — which is precisely what both
of them did, tuned for dark, drawing dark grey on white the moment a light theme
existed.

`lib/theme.ts::chartPalette()` reads the `--chart-*` tokens off the document at render
time and hands them over. The values live in `index.css` beside every other token, so
the chart cannot drift from the UI around it. A theme flip dispatches `mt:theme`,
which both canvases listen for and rebuild on.

---

## The accent is green, and that created a problem worth solving properly

Green already means something here: **up**. Making it the brand colour risks chrome
and state reading as the same thing — an active nav pill and a +3% gain drawn in one
colour, which is exactly the collapse this system exists to prevent.

The resolution is **value, not hue**:

| Role | Dark | Light |
|---|---|---|
| Accent (nav, focus, buttons) | `#10B981` emerald-500 | `#047857` emerald-700 |
| Gain (numbers only) | `#6EE7B7` emerald-300 | `#059669` emerald-600 |

Same family, so the palette is coherent. Two clear steps apart in luminance, so a gain
still pops off a green nav rail. `test_accent_and_gain_are_distinguishable` pins the
separation at >0.045 luminance in both themes, and
`test_gain_and_loss_remain_opposite` makes sure moving the accent did not drag gain
toward loss.

## The command palette

`⌘K` / `Ctrl-K` from anywhere. Jump to any shortlisted symbol, any page, or any action.

The shortlist is sorted by rank — the right default, and the wrong thing when you
already know the symbol you came for. Today that means scanning sixteen rows for
`SAILIFE`, or sorting by symbol and losing the rank order you were reading. The
palette turns that into four keystrokes, and it is the one interaction pattern that
gets *faster* the more it is used.

**What it deliberately does not do:** fuzzy matching, history, recent items. Prefix
beats contains, and both beat nothing. With a few hundred candidates an exact rule
always lands where the typist expects, and a palette that guesses is one you cannot
trust to land on the row you meant. Scope is the feature.

A shortcut nobody knows about is a shortcut nobody uses, so the sidebar carries a
visible search affordance with `⌘K` printed on its face — it teaches itself.

It is a real dialog: `role="dialog"`, `aria-modal`, Escape closes, and clicking the
scrim closes it. A modal only the keyboard can dismiss is a trap for whoever opened it
by accident.

## Loading is a skeleton, not a spinner

A spinner says "something is happening". A skeleton says "four cards and a table are
arriving" — the more useful sentence — and because the shapes match what replaces
them, **the layout does not jump** when the real thing lands. The jump is the part
people actually notice.

The shimmer stops under reduced motion, and `aria-busy` plus a visually-hidden line
carry the same message to anyone not looking at it.

## Motion

GSAP 3.15 (free commercial licence, no attribution required), driven by the **same
tokens as the CSS** so the app accelerates one way rather than two.

Every animation has to do one of three jobs:

| Job | Example |
|---|---|
| **Orient** | a stagger on a list tells you it is a list, and in what order |
| **Direct** | a value that counts up pulls the eye to the number that changed |
| **Reassure** | a panel that fades in says the data arrived; a jump-cut cannot |

Only two numbers count up — breadth, and prospective heat. Animating every figure on
a dense screen turns a dashboard into a slot machine, and a price that rolls is a
price you cannot read. Counted elements render with their **final** text and are
animated over, so a failed timeline leaves the right number on screen rather than a
zero.

`test_no_dead_motion_helpers` asserts every exported helper is actually used
somewhere. It earned its place immediately: `flash()` had been written and never
wired, and `countUp()` was documented but not connected. The first was deleted, the
second wired. A library file full of unused helpers is decoration.

Anything merely pretty is not there. No parallax, no scroll-jacking, no entrance on
every scroll — a shortlist that re-animates each time you scroll past it is a
shortlist you cannot read. This is a tool someone opens twenty times a day, and motion
that delights on the first view is friction on the twentieth. Hence the deliberately
quick scale: 90ms / 160ms / 240ms / 400ms.

### Reduced motion is an exit, not a setting

Every helper in `lib/motion.ts` checks `prefersReducedMotion()` and, if set, applies
the **end state immediately** — not a faster animation, none.

The element must still end up visible. The failure mode of animating opacity from 0
is a permanently invisible app for anyone who asked their OS for less movement, which
is far worse than an animation they did not want. `test_motion_helpers_all_honour_reduced_motion`
asserts every exported helper has the guard, and the Playwright pass asserts that
under `reduced-motion: reduce` **zero** elements are left below 0.9 opacity.

---

## Geometry, type and elevation

* **Spacing** — one 8px base. Everything is a multiple.
* **Radius** — three: `12px` cards, `7px` pills, `18px` the outer shell.
* **Type** — five sizes, and no others. The app once carried eleven ad-hoc values,
  several within half a pixel of each other, which reads as noise rather than
  hierarchy. A sixth means deciding it earns a level; a test pins the count at five.
* **One family.** Montserrat ships real tabular figures, so numeric columns align via
  `font-variant-numeric` rather than by switching to a monospace face.

**Elevation flips between themes.** On a near-black ground a shadow is invisible, so
the border carries the separation; on white a border is a hard line, so the shadow
carries it and the border softens. Same tokens, different weights — which is why both
are declared in one place rather than each card guessing.

---

## Focus and input

One focus ring, on everything focusable, never removed without a replacement.
`:focus-visible` rather than `:focus`, so a mouse click does not leave a ring behind —
the reason people delete outlines altogether and break keyboard use.

Clickable table rows are not buttons but are still reachable, and get an inset outline
so the ring is visible against a dense grid.

---

## Budget

| Chunk | gzipped |
|---|---|
| Entry | ~97 KB |
| Lightweight Charts (lazy) | ~60 KB |
| Route chunks (History, Docs, Snapshot) | 1–12 KB each |

The entry chunk was **141 KB** before the charting library was split out, **68 KB**
after, and ~97 KB once GSAP was added for the motion system. `test_entry_chunk_stays_within_budget`
defends a **100 KB** ceiling — enough headroom for a component or two, and it fails
loudly if a heavy dependency arrives without anyone deciding to accept the cost.

`tests/test_ui_system.py` also pins that the charting library stays a separate chunk,
that the route chunks stay split, and that `gsap/all` is never imported (it would pull
every plugin for the four helpers actually used).

---

## What the reference material contributed

The brief cited [superdesign.dev](https://superdesign.dev/) and
[supahero.io](https://supahero.io/). Being straight about what they are:

* **superdesign.dev** is an AI tool that generates UI from prompts. It is not a design
  guidance resource, and there is no system there to adopt.
* **supahero.io** is a gallery of **hero sections** — landing-page openers for
  marketing sites. Those patterns are about converting a first-time visitor: a large
  headline, a single CTA, big imagery, motion on scroll.

None of that transfers to a dense end-of-day scanner opened twenty times a day by
people who already know what it does. Applying hero-section conventions here would
make the tool worse — a 3D animated header above a shortlist is cost with no benefit.

What *did* transfer, and is in this system: **grouping and hierarchy** (the four
labelled control rows, the metrics columns, the pattern cards), **generous surface
treatment** (soft elevation, real radii, breathing room), and **considered motion** —
which is what actually distinguishes the two dashboard mockups in the brief from
ordinary work.

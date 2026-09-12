import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { Candidate } from '../lib/api'
import { pctile } from '../lib/format'
import { expand } from '../lib/motion'

// ⌘K / Ctrl-K. The fastest path to any name on the list, and to the handful of things
// this app can do.
//
// WHY A TOOL LIKE THIS EARNS ONE
// The shortlist is sorted by rank, which is the right default and the wrong thing
// when you already know the symbol you came for. Today that means scanning a
// sixteen-row table for "SAILIFE", or sorting by symbol and losing the rank order you
// were reading. A palette turns "where is it" into four keystrokes, and it is the one
// interaction pattern that gets faster the more you use it rather than slower.
//
// WHAT IT DELIBERATELY DOES NOT DO
// No fuzzy matching across arbitrary fields, no history, no recent-items list. A
// palette that guesses is a palette you cannot trust to land on the row you meant,
// and this one addresses a list of at most a few hundred names where a prefix match
// is exact and predictable. Scope is the feature.

export interface Command {
  id: string
  label: string
  hint?: string
  group: string
  run: () => void
}

function score(query: string, text: string): number {
  // Prefix beats contains, and both beat nothing. Deliberately not fuzzy: with a
  // few hundred candidates an exact rule always lands where the typist expects,
  // which matters more than tolerating a typo.
  const q = query.toLowerCase()
  const t = text.toLowerCase()
  if (!q) return 1
  if (t.startsWith(q)) return 3
  if (t.includes(q)) return 2
  return 0
}

export default function CommandPalette({
  candidates,
  onTheme,
  themeLabel,
}: {
  candidates: Candidate[]
  onTheme: () => void
  themeLabel: string
}) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [active, setActive] = useState(0)
  const nav = useNavigate()
  const inputRef = useRef<HTMLInputElement | null>(null)
  const panelRef = useRef<HTMLDivElement | null>(null)
  const listRef = useRef<HTMLDivElement | null>(null)

  const close = useCallback(() => {
    setOpen(false)
    setQ('')
    setActive(0)
  }, [])

  const commands: Command[] = useMemo(() => {
    const out: Command[] = candidates.map((c) => ({
      id: `sym:${c.isin}`,
      label: c.symbol,
      // Formatted, not raw. rs_pctile is a 0-1 float and rendered straight it reads
      // "RS 0.9636504253673627", which is not a number anyone can use.
      hint: `#${c.rank} · ${c.sector ?? 'unclassified'} · RS ${pctile(c.rs_pctile)}`,
      group: 'Shortlist',
      run: () => nav(`/snapshot/${encodeURIComponent(c.isin)}`),
    }))
    out.push(
      { id: 'go:dash', label: 'Dashboard', group: 'Go', run: () => nav('/') },
      { id: 'go:hist', label: 'Last 2 weeks', group: 'Go', run: () => nav('/history') },
      { id: 'go:guide', label: 'Guide', group: 'Go', run: () => nav('/guide') },
      {
        id: 'act:theme',
        label: `Switch to the ${themeLabel} theme`,
        group: 'Actions',
        run: onTheme,
      },
      {
        id: 'act:health',
        label: 'Open /api/health',
        group: 'Actions',
        run: () => window.open('/api/health', '_blank', 'noreferrer'),
      },
    )
    return out
  }, [candidates, nav, onTheme, themeLabel])

  const results = useMemo(() => {
    const scored = commands
      .map((c) => ({ c, s: Math.max(score(q, c.label), score(q, c.group) ? 1 : 0) }))
      .filter((x) => x.s > 0)
      .sort((a, b) => b.s - a.s)
    // Capped: a palette that returns 300 rows is a table, and scrolling one defeats
    // the point of having typed at all.
    return scored.slice(0, 12).map((x) => x.c)
  }, [commands, q])

  // ⌘K anywhere, Escape to leave. Registered on the window because the whole point is
  // that it works without first clicking something.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setOpen((v) => !v)
        return
      }
      if (e.key === 'Escape' && open) {
        e.preventDefault()
        close()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, close])

  useEffect(() => {
    if (open) {
      // Focus after paint, or the input does not exist yet to receive it.
      requestAnimationFrame(() => inputRef.current?.focus())
      if (panelRef.current) expand(panelRef.current, true)
    }
  }, [open])

  useEffect(() => setActive(0), [q])

  // Keep the highlighted row in view when arrowing past the fold.
  useEffect(() => {
    const el = listRef.current?.querySelector<HTMLElement>('[data-active="true"]')
    el?.scrollIntoView({ block: 'nearest' })
  }, [active])

  if (!open) return null

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActive((i) => (i + 1) % Math.max(1, results.length))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActive((i) => (i - 1 + results.length) % Math.max(1, results.length))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      const cmd = results[active]
      if (cmd) {
        cmd.run()
        close()
      }
    }
  }

  let lastGroup = ''

  return (
    <div className="cmdk" role="dialog" aria-modal="true" aria-label="Command palette">
      {/* Clicking away closes it. A modal you can only escape with the keyboard is a
          trap for anyone who opened it by accident. */}
      <button className="cmdk__scrim" onClick={close} aria-label="Close" tabIndex={-1} />
      <div className="cmdk__panel" ref={panelRef}>
        <div className="cmdk__field">
          <svg className="cmdk__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
               strokeWidth="1.8" strokeLinecap="round" aria-hidden>
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.2-3.2" />
          </svg>
          <input
            ref={inputRef}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Jump to a symbol, a page, or an action…"
            aria-label="Search"
            spellCheck={false}
            autoComplete="off"
          />
          <kbd className="cmdk__kbd">esc</kbd>
        </div>

        <div className="cmdk__list" ref={listRef} role="listbox">
          {results.length === 0 && (
            <div className="cmdk__empty">
              Nothing matches “{q}”. The shortlist holds {candidates.length} name
              {candidates.length === 1 ? '' : 's'} today.
            </div>
          )}
          {results.map((c, i) => {
            const header = c.group !== lastGroup ? c.group : null
            lastGroup = c.group
            return (
              <div key={c.id}>
                {header && <div className="cmdk__group">{header}</div>}
                <button
                  className={`cmdk__row${i === active ? ' cmdk__row--on' : ''}`}
                  data-active={i === active}
                  role="option"
                  aria-selected={i === active}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => {
                    c.run()
                    close()
                  }}
                >
                  <span className="cmdk__label">{c.label}</span>
                  {c.hint && <span className="cmdk__hint">{c.hint}</span>}
                </button>
              </div>
            )
          })}
        </div>

        <div className="cmdk__foot">
          <span><kbd>↑</kbd><kbd>↓</kbd> move</span>
          <span><kbd>↵</kbd> open</span>
          <span><kbd>esc</kbd> close</span>
        </div>
      </div>
    </div>
  )
}

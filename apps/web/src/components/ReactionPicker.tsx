'use client'

import { useEffect, useRef, useState } from 'react'
import type { ReactionKind } from '@/lib/api'
import { REACTIONS } from '@/lib/talk'

/** Long enough for the click that follows a tap to land before anything on screen moves. */
const AFTER_TAP_MS = 300

interface Props {
  mine: ReactionKind | null
  busy: boolean
  onPick: (kind: ReactionKind) => void
  /** Whose comment it is about, for screen readers: there is one of these on every comment. */
  to?: string
}

/** The button "React" and the five to choose from, on an entry (row 122) or a comment (row 166):
 *  `button` goes in the row of actions, `choices` below it. */
export function useReactionPicker({ mine, busy, onPick, to }: Props) {
  const [picking, setPicking] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const choices = useRef<HTMLDivElement>(null)
  const chosen = REACTIONS.find((r) => r.kind === mine)

  // A tap anywhere else closes the choices. Not on pointerdown, which also starts a scroll;
  // and not at once: what is below moves up, and the tap would miss what it was meant for.
  useEffect(() => {
    if (!picking) return
    let timer: ReturnType<typeof setTimeout> | undefined
    function onTap(e: Event) {
      const at = e.target as Node
      if (choices.current?.contains(at) || button.current?.contains(at)) return
      timer = setTimeout(() => setPicking(false), AFTER_TAP_MS)
    }
    document.addEventListener('pointerup', onTap)
    return () => {
      document.removeEventListener('pointerup', onTap)
      clearTimeout(timer)
    }
  }, [picking])

  function close() {
    setPicking(false)
    button.current?.focus()
  }

  const label = chosen ? `${chosen.emoji} ${chosen.label}` : 'React'
  return {
    button: (
      <button
        ref={button}
        type="button"
        className={`talk-action${chosen ? ' chosen' : ''}`}
        aria-label={to && `${label}${chosen ? ', your reaction' : ''} to ${to}`}
        aria-expanded={picking}
        // Not `disabled`, which would drop the focus that close() puts here.
        aria-disabled={busy}
        onClick={() => {
          if (!busy) setPicking(!picking)
        }}
      >
        {label}
      </button>
    ),
    choices: picking && (
      <div
        ref={choices}
        role="group"
        aria-label="Reactions"
        className="talk-picker"
        onKeyDown={(e) => {
          if (e.key === 'Escape') close()
        }}
      >
        {REACTIONS.map(({ kind, emoji, label: name }) => (
          <button
            key={kind}
            type="button"
            aria-pressed={kind === mine}
            onClick={() => {
              close()
              onPick(kind)
            }}
          >
            <span aria-hidden="true">{emoji}</span>
            <small>{name}</small>
          </button>
        ))}
      </div>
    ),
  }
}

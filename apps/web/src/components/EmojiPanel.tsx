'use client'

import { useEffect, useState, type ComponentType } from 'react'
import type { EmojiListProps } from '@/components/EmojiList'

interface Props {
  onPick: (emoji: string) => void
  onClose: () => void
}

/** What the emoji button opens (row 168). Most people never do, so the list's code comes now. By
 *  hand and not with next/dynamic: when that can't fetch the code (offline, or a tab from before a
 *  deploy), Next replaces the whole page, and what was being written is gone. */
export function EmojiPanel({ onPick, onClose }: Props) {
  const [List, setList] = useState<ComponentType<EmojiListProps> | null>(null)
  const [failed, setFailed] = useState(false)
  const [tries, setTries] = useState(0)

  useEffect(() => {
    let closed = false
    import('@/components/EmojiList').then(
      (m) => { if (!closed) setList(() => m.default) },
      () => { if (!closed) setFailed(true) },
    )
    return () => { closed = true }
  }, [tries])

  return (
    <div
      className="emoji-list"
      role="group"
      aria-label="Add an emoji"
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose()
      }}
    >
      {failed ? (
        <>
          <p className="error-message" role="alert">Emoji could not be loaded.</p>
          <button
            type="button"
            className="btn btn-secondary"
            autoFocus
            onClick={() => {
              setFailed(false)
              setTries(tries + 1)
            }}
          >
            Try again
          </button>
        </>
      ) : List ? (
        <List onPick={onPick} onFail={() => setFailed(true)} />
      ) : (
        <p className="talk-note" role="status">Loading…</p>
      )}
    </div>
  )
}

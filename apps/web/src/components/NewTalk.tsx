'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { api, type NewTalk, type NewTalkEntry } from '@/lib/api'
import { formatDateRange } from '@/lib/date'
import { newTalkParts } from '@/lib/talk'
import { useOnReturn } from '@/lib/useOnReturn'

const FIRST_ROWS = 3

export interface News {
  entries: NewTalkEntry[]
  byEntry: Record<string, NewTalkEntry>
  /** Rejects when it was not saved. */
  markAll: () => Promise<void>
}

/**
 * The entries of your own diary with comments or reactions you haven't seen (row 155). Null: not
 * your diary, or not known yet. A failure to load shows none: the page works without them.
 */
export function useNewTalk(diaryId: string | null): News {
  const [loaded, setLoaded] = useState<{ of: string; found: NewTalk } | null>(null)
  // Counts the questions: an older, slower answer must not undo a newer one.
  const asked = useRef(0)

  const ask = useCallback(async (of: string) => {
    const mine = ++asked.current
    try {
      const found = await api.talk.newIn(of)
      if (mine === asked.current) setLoaded({ of, found })
    } catch {}
  }, [])

  useEffect(() => {
    if (diaryId !== null) void Promise.resolve().then(() => ask(diaryId))
  }, [diaryId, ask])

  // Back on the page: an entry may have been opened in another tab, or somebody said more.
  useOnReturn(() => {
    if (diaryId !== null) void ask(diaryId)
  })

  const found = loaded !== null && loaded.of === diaryId ? loaded.found : null
  const entries = found?.entries ?? []
  return {
    entries,
    byEntry: Object.fromEntries(entries.map((e) => [e.entry_id, e])),
    markAll: async () => {
      if (diaryId === null || !found?.as_of) return
      await api.talk.allSeen(diaryId, found.as_of)
      setLoaded({ of: diaryId, found: { ...found, entries: [] } })
      await ask(diaryId)
    },
  }
}

export function NewTalkTags({ entry }: { entry: NewTalkEntry }) {
  return newTalkParts(entry).map((part) => <span key={part} className="new-tag">{part}</span>)
}

/** At the top of your diary, as the entry may be far down the list. Nothing without news. */
export function NewTalkBox({ news }: { news: News }) {
  const [all, setAll] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  if (news.entries.length === 0) return null

  const shown = all ? news.entries : news.entries.slice(0, FIRST_ROWS)
  const more = news.entries.length - shown.length

  async function markAll() {
    setBusy(true)
    setFailed(false)
    try {
      await news.markAll()
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card on-this-day new-talk" aria-label="New since you last looked">
      <h2>New since you last looked</h2>
      <ul>
        {shown.map((e) => (
          <li key={e.entry_id}>
            <Link href={`/entries/${e.entry_id}#comments`}>
              <span className="on-this-day-text">
                <span className="on-this-day-title">{e.title?.trim() || '(no title yet)'}</span>
                <span className="on-this-day-when">{formatDateRange(e.entry_date, e.entry_end_date)}</span>
              </span>
              <span className="new-talk-tags"><NewTalkTags entry={e} /></span>
            </Link>
          </li>
        ))}
      </ul>
      <div className="new-talk-buttons">
        {more > 0 && (
          <button type="button" className="feed-card-more" onClick={() => setAll(true)}>{`Show ${more} more`}</button>
        )}
        <button type="button" className="feed-card-more" onClick={markAll} disabled={busy}>Mark all as seen</button>
      </div>
      {failed && <p role="alert" className="error-message">Not marked as seen. Try again.</p>}
    </section>
  )
}

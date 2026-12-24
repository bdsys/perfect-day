'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { PhotoThumbnail } from '@/components/PhotoThumbnail'
import { api, type Memory, type OnThisDay } from '@/lib/api'
import { formatDateRange } from '@/lib/date'
import { useOnReturn } from '@/lib/useOnReturn'

const FIRST_ROWS = 3

const ask = (of: string) => (of === 'feed' ? api.onThisDay.feed() : api.onThisDay.diary(of))

/**
 * What the card shows: for `feed`, the diaries shared with you; else one diary, by id. Null
 * while there is nothing to go on. A failure stays null: the page works without the card.
 */
export function useOnThisDay(of: string | null): OnThisDay | null {
  const [loaded, setLoaded] = useState<{ of: string; found: OnThisDay } | null>(null)

  useEffect(() => {
    if (of === null) return
    let live = true
    ask(of).then(
      (found) => {
        if (live) setLoaded({ of, found })
      },
      () => {},
    )
    return () => {
      live = false
    }
  }, [of])

  // Back on the page: an entry may be gone, or not for this person any more.
  useOnReturn(() => {
    if (of === null) return
    ask(of).then(
      (found) => setLoaded((cur) => (cur?.of === of ? { of, found } : cur)),
      () => {},
    )
  })

  return loaded?.of === of ? loaded.found : null
}

function howLongAgo(memory: Memory): string {
  if (memory.years_ago === 0) return formatDateRange(memory.entry_date, memory.entry_end_date)
  return memory.years_ago === 1 ? '1 year ago' : `${memory.years_ago} years ago`
}

/** Entries from this day in earlier years (P-1). Renders nothing when there are none. */
export function OnThisDayCard({ found, showDiary = false }: { found: OnThisDay | null; showDiary?: boolean }) {
  const [all, setAll] = useState(false)
  if (!found || found.memories.length === 0) return null

  const heading = found.kind === 'month' ? 'A month ago today' : 'On this day'
  const shown = all ? found.memories : found.memories.slice(0, FIRST_ROWS)
  const more = found.memories.length - shown.length

  return (
    <section className="card on-this-day" aria-label={heading}>
      <h2>{heading}</h2>
      <ul>
        {shown.map((m) => (
          <li key={m.id}>
            <Link href={`/entries/${m.id}`}>
              {m.photo_id && <PhotoThumbnail photoId={m.photo_id} alt="" className="on-this-day-photo" />}
              <span className="on-this-day-text">
                <span className="on-this-day-title">{m.title?.trim() || '(no title yet)'}</span>
                <span className="on-this-day-when">
                  {showDiary ? `${howLongAgo(m)} · ${m.diary_name}` : howLongAgo(m)}
                </span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
      {more > 0 && (
        <button type="button" className="feed-card-more" onClick={() => setAll(true)}>{`Show ${more} more`}</button>
      )}
    </section>
  )
}

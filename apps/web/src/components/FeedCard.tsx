'use client'

import { useRef, useState } from 'react'
import Link from 'next/link'
import { EntryTalk } from '@/components/EntryTalk'
import { FeedPhotos } from '@/components/FeedPhotos'
import { NamedText } from '@/components/NamedText'
import { PersonAvatar } from '@/components/PersonAvatar'
import type { FeedEntry } from '@/lib/api'
import { STATUS_LABELS } from '@/lib/entryAudience'
import { formatDateRange } from '@/lib/date'
import { plural } from '@/lib/talk'

const WHOLE_CHARS = 320
const WHOLE_LINES = 6
// Shorter than WHOLE_CHARS, so "Read more" never opens just a word or two.
const START_CHARS = 280

/** The first lines of a long story; null when it is short enough to show whole. */
function startOf(story: string): string | null {
  const lines = story.split('\n')
  if (story.length <= WHOLE_CHARS && lines.length <= WHOLE_LINES) return null
  const start = lines.slice(0, WHOLE_LINES).join('\n')
  if (start.length <= START_CHARS) return `${start.trimEnd()}…`
  const cut = start.slice(0, START_CHARS)
  const lastSpace = cut.search(/\s\S*$/)
  return `${(lastSpace > 0 ? cut.slice(0, lastSpace) : cut).trimEnd()}…`
}

/** One entry of a diary shared with you, or one you are tagged in: whose, when, the photos and
 *  the whole story. */
export function FeedCard({ entry, isNew, newPhotos = 0 }: { entry: FeedEntry; isNew: boolean; newPhotos?: number }) {
  const [expanded, setExpanded] = useState(false)
  const storyText = useRef<HTMLParagraphElement>(null)
  const title = entry.title?.trim() || '(no title yet)'
  const story = entry.body_markdown?.trim() ?? ''
  const start = expanded ? null : startOf(story)
  const names = entry.tagged_names ?? []

  return (
    <article className="feed-card">
      <header className="feed-card-who">
        <PersonAvatar person={entry.owner} size={32} />
        <div className="feed-card-names">
          {entry.tagged ? (
            <span className="feed-card-diary">{entry.owner.name}</span>
          ) : (
            <Link href={`/diaries/${entry.diary_id}`} className="feed-card-diary">{entry.diary_name}</Link>
          )}
          <p>{`${entry.tagged ? 'You’re tagged' : entry.owner.name} · ${formatDateRange(entry.entry_date, entry.entry_end_date)}${entry.child_age ? ` · ${entry.child_age}` : ''}${names.length > (entry.tagged ? 1 : 0) ? ` · ${names.length} tagged` : ''}`}</p>
        </div>
        {entry.just_us && <span className="status-badge status-just_us">{STATUS_LABELS.just_us}</span>}
        {isNew && <span className="new-tag">{newPhotos > 0 ? plural(newPhotos, 'new photo') : 'New'}</span>}
      </header>
      {entry.photo_ids.length > 0 && <FeedPhotos photoIds={entry.photo_ids} label={title} day={entry.entry_date} />}
      <div className="feed-card-text">
        <h2><Link href={`/entries/${entry.id}`}>{title}</Link></h2>
        {story && <p ref={storyText} tabIndex={-1} className="feed-card-story"><NamedText text={start ?? story} names={names} /></p>}
        {start !== null && (
          <button
            type="button"
            className="feed-card-more"
            onClick={() => {
              setExpanded(true)
              // This button goes away; without this the keyboard would go back to the top of the page.
              storyText.current?.focus({ preventScroll: true })
            }}
          >
            Read more
          </button>
        )}
      </div>
      <EntryTalk entryId={entry.id} justUs={entry.just_us} start={{ reactions: entry.reactions, comments: entry.comment_count }} />
    </article>
  )
}

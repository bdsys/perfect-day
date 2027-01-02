'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { api, type Entry } from '@/lib/api'
import { selfShareChanged, sharesItself, TOO_LATE } from '@/lib/selfShare'
import { SelfShareLine } from './SelfShareLine'

/**
 * After a photo was added to an entry from another page (row 169): if that entry now shares
 * itself, its story, when it goes out and how to stop it. It may be the only time anybody
 * reads it before the family does. Nothing for any other entry. Without `onDone`, what is
 * around it closes it.
 */
export function AddedToDraft({ entryId, onDone }: { entryId: string; onDone?: () => void }) {
  const [entry, setEntry] = useState<Entry | null>(null)
  const [kept, setKept] = useState(false)
  const [late, setLate] = useState(false)

  const load = useCallback(async () => {
    try {
      setEntry(await api.entries.get(entryId))
    } catch {
      // The banner on the other pages still tells them.
    }
  }, [entryId])
  useEffect(() => {
    void Promise.resolve().then(load).then(() => selfShareChanged(entryId))
  }, [load, entryId])

  if (!entry || !(kept || late || sharesItself(entry.self_share))) return null
  const title = entry.title?.trim() || 'Your entry'
  return (
    <section className="sharing-soon" aria-label={title}>
      <h2>{title}</h2>
      {late ? (
        <>
          <p className="error-message" role="alert">{TOO_LATE}</p>
          <Link href={`/entries/${entryId}`} className="btn btn-primary">Open it</Link>{' '}
        </>
      ) : kept ? (
        <p role="status">It stays a draft. <Link href={`/entries/${entryId}`}>Open it</Link></p>
      ) : (
        <>
          <p>Nobody checks that the story is true, so read it now.</p>
          <SelfShareLine
            entry={entry}
            onKept={(self_share) => {
              setEntry({ ...entry, self_share })
              setKept(true)
            }}
            onGone={(tooLate) => {
              setLate(tooLate)
              void load()
            }}
          />
          <div className="self-share-story">{entry.body_markdown}</div>
          <Link href={`/entries/${entryId}`} className="btn btn-secondary">Change it</Link>{' '}
        </>
      )}
      {onDone && <button type="button" className="btn btn-secondary" onClick={onDone}>Close</button>}
    </section>
  )
}

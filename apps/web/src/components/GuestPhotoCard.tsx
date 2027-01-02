'use client'

import { useEffect, useState } from 'react'
import { api, type Entry, type InboxDiary, type InboxGuestPhoto } from '@/lib/api'
import { formatListDate } from '@/lib/date'
import { limitMessage } from '@/lib/plan'
import { useGuestPhotoBlob } from '@/lib/useGuestPhotoBlob'

interface Props {
  photo: InboxGuestPhoto
  /** The diary it was sent to. On a read-only one adding is refused, deleting is not. */
  diary: InboxDiary | undefined
  /** The photo was added or deleted: take it off the page. */
  onGone: (id: string) => void
  /** And it is on this entry now. */
  onAdded: (entryId: string) => void
}

type EntryChoice = Pick<Entry, 'id' | 'title'>

/** One photo from a guest, waiting for the parent to add it to an entry or delete it. */
export default function GuestPhotoCard({ photo, diary, onGone, onAdded }: Props) {
  const diaryId = photo.diary_id
  const { src, error: thumbError } = useGuestPhotoBlob(photo.id)
  const [adding, setAdding] = useState(false)
  const [day, setDay] = useState(photo.suggested_date)
  const [entries, setEntries] = useState<{ day: string; list: EntryChoice[] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!adding || !day) return
    let cancelled = false
    api.entries.list(diaryId, { from: day, to: day })
      .then((list) => { if (!cancelled) setEntries({ day, list }) })
      .catch(() => { if (!cancelled) setEntries({ day, list: [] }) })
    return () => { cancelled = true }
  }, [adding, day, diaryId])

  async function run(action: () => Promise<unknown>) {
    setError('')
    setBusy(true)
    try {
      await action()
      onGone(photo.id)
    } catch (e: unknown) {
      setError(limitMessage(e, diary) ?? 'Something went wrong. Please try again.')
      setBusy(false)
    }
  }

  const add = (put: () => Promise<{ entry_id: string }>) =>
    run(async () => onAdded((await put()).entry_id))

  function remove() {
    if (!window.confirm("Delete this photo? It can't be brought back.")) return
    void run(() => api.guestPhotos.remove(photo.id))
  }

  const source = photo.source_kind === 'party'
    ? (photo.source_title ? `Invitation: ${photo.source_title}` : 'From a deleted invitation')
    : (photo.source_day ? `Asked for ${formatListDate(photo.source_day)}` : 'Asked for photos')
  const listed = entries?.day === day ? entries.list : null

  return (
    <article className="card" style={{ marginBottom: '0.75rem' }}>
      {src ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={src} alt={`Photo from ${photo.sender_name}`} style={{ maxWidth: '100%', maxHeight: 240, borderRadius: 8 }} />
      ) : thumbError ? (
        <p style={{ color: 'var(--text-muted)' }}>Couldn&apos;t load this photo.</p>
      ) : (
        <div style={{ height: 120 }} aria-hidden="true" />
      )}
      <p style={{ margin: '0.5rem 0 0', fontWeight: 600 }}>{`From ${photo.sender_name}`}</p>
      {diary && <p style={{ margin: 0 }}>{`For ${diary.name}`}</p>}
      <p style={{ margin: 0 }}>{source}</p>
      {photo.taken_at && <p style={{ margin: 0 }}>{`Taken ${formatListDate(photo.suggested_date)}`}</p>}
      <p style={{ margin: 0, color: 'var(--text-muted)' }}>{`Deleted ${formatListDate(photo.delete_after)} unless you add it`}</p>
      {error && <p className="error-message" role="alert" style={{ marginTop: '0.5rem' }}>{error}</p>}

      {adding && (
        <div style={{ marginTop: '0.75rem' }}>
          <label>
            Day
            <input type="date" value={day} onChange={(e) => e.target.value && setDay(e.target.value)} />
          </label>
          <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', marginTop: '0.5rem' }}>
            {listed === null ? (
              <span>Loading…</span>
            ) : (
              <>
                {listed.map((en) => (
                  <button key={en.id} type="button" className="btn btn-secondary" disabled={busy}
                    onClick={() => add(() => api.guestPhotos.add(photo.id, { entry_id: en.id }))}>
                    {en.title || 'Untitled entry'}
                  </button>
                ))}
                <button type="button" className="btn btn-secondary" disabled={busy}
                  onClick={() => add(() => api.guestPhotos.add(photo.id, { entry_date: day }))}>
                  {`New entry on ${formatListDate(day)}`}
                </button>
              </>
            )}
          </div>
        </div>
      )}

      <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.75rem' }}>
        <button type="button" className="btn btn-primary" disabled={busy || (diary?.read_only ?? false)} onClick={() => setAdding((a) => !a)}>
          Add to diary
        </button>
        <button type="button" className="btn btn-secondary" disabled={busy} onClick={remove}>
          Delete
        </button>
      </div>
    </article>
  )
}

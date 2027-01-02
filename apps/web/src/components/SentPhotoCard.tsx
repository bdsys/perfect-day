'use client'

import { useEffect, useState } from 'react'
import { PhotoThumbnail } from '@/components/PhotoThumbnail'
import { api, type Diary, type Entry, type InboxSentPhoto } from '@/lib/api'
import { dateInZone, formatListDate } from '@/lib/date'
import { limitMessage } from '@/lib/plan'

export type DiaryChoice = Pick<Diary, 'id' | 'name'>
type EntryChoice = Pick<Entry, 'id' | 'title'>

async function download(photo: InboxSentPhoto) {
  if (!photo.photo_id) return
  const blob = await api.photos.get(photo.photo_id, 'full')
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `photo-${dateInZone(photo.taken_at ?? photo.received_at)}.jpg`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

interface Props {
  photo: InboxSentPhoto
  /** The diaries this person can add to; null until known. */
  diaries: DiaryChoice[] | null
  /** The photo was added or deleted: take it off the page. */
  onGone: (id: string) => void
  /** And it is on this entry now. */
  onAdded: (entryId: string) => void
}

/** One photo another parent sent, waiting to be added to a diary or deleted. */
export default function SentPhotoCard({ photo, diaries, onGone, onAdded }: Props) {
  const [adding, setAdding] = useState(false)
  const [diaryId, setDiaryId] = useState('')
  const [day, setDay] = useState(dateInZone(photo.taken_at ?? new Date()))
  const [entries, setEntries] = useState<{ key: string; list: EntryChoice[] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const chosen = diaryId || diaries?.[0]?.id || ''
  const key = `${chosen}|${day}`

  useEffect(() => {
    if (!adding || !chosen || !day) return
    let cancelled = false
    api.entries.list(chosen, { from: day, to: day })
      .then((list) => { if (!cancelled) setEntries({ key, list }) })
      .catch(() => { if (!cancelled) setEntries({ key, list: [] }) })
    return () => { cancelled = true }
  }, [adding, chosen, day, key])

  async function run(action: () => Promise<unknown>) {
    setError('')
    setBusy(true)
    try {
      await action()
      onGone(photo.id)
    } catch (e: unknown) {
      setError(limitMessage(e) ?? 'Something went wrong. Please try again.')
      setBusy(false)
    }
  }

  const add = (put: () => Promise<{ entry_id: string }>) =>
    run(async () => onAdded((await put()).entry_id))

  function remove() {
    if (!window.confirm("Delete this photo? It can't be brought back.")) return
    void run(() => api.receivedPhotos.remove(photo.id))
  }

  const listed = entries?.key === key ? entries.list : null

  return (
    <article className="card" style={{ marginBottom: '0.75rem' }}>
      {photo.status === 'ready' && photo.photo_id ? (
        <PhotoThumbnail photoId={photo.photo_id} alt={`Photo from ${photo.from_name}`} className="thumbnail" />
      ) : photo.status === 'processing' ? (
        <p>Getting ready…</p>
      ) : (
        <p>This photo couldn&apos;t be copied.</p>
      )}
      <p style={{ margin: '0.5rem 0 0', fontWeight: 600 }}>{`From ${photo.from_name}`}</p>
      <p style={{ margin: 0 }}>Sent to you</p>
      {photo.taken_at && <p style={{ margin: 0 }}>{`Taken ${formatListDate(dateInZone(photo.taken_at))}`}</p>}
      {photo.status === 'ready' && (
        <p style={{ margin: 0, color: 'var(--text-muted)' }}>Stays here until you add or delete it</p>
      )}
      {error && <p className="error-message" role="alert" style={{ marginTop: '0.5rem' }}>{error}</p>}

      {adding && (
        <div style={{ marginTop: '0.75rem' }}>
          {diaries !== null && diaries.length === 0 ? (
            <p>Make a diary first, then add this photo to it.</p>
          ) : (
            <>
              <label>
                Diary
                <select value={chosen} onChange={(e) => setDiaryId(e.target.value)}>
                  {(diaries ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                </select>
              </label>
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
                        onClick={() => add(() => api.receivedPhotos.add(photo.id, { diary_id: chosen, entry_id: en.id }))}>
                        {en.title || 'Untitled entry'}
                      </button>
                    ))}
                    <button type="button" className="btn btn-secondary" disabled={busy}
                      onClick={() => add(() => api.receivedPhotos.add(photo.id, { diary_id: chosen, entry_date: day }))}>
                      {`New entry on ${formatListDate(day)}`}
                    </button>
                  </>
                )}
              </div>
            </>
          )}
        </div>
      )}

      <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.75rem', flexWrap: 'wrap' }}>
        {photo.status === 'ready' && (
          <>
            <button type="button" className="btn btn-secondary" disabled={busy}
              onClick={() => { download(photo).catch(() => setError('Something went wrong. Please try again.')) }}>
              Download
            </button>
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => setAdding((a) => !a)}>
              Add to a diary
            </button>
          </>
        )}
        {photo.status !== 'processing' && (
          <button type="button" className="btn btn-secondary" disabled={busy} onClick={remove}>
            Delete
          </button>
        )}
      </div>
    </article>
  )
}

'use client'

import { Suspense, useCallback, useEffect, useState } from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import { PhotoThumbnail } from '@/components/PhotoThumbnail'
import { api, type Diary, type Entry, type ReceivedPhoto } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { formatListDate } from '@/lib/date'
import { limitMessage } from '@/lib/plan'
import { usePolling } from '@/lib/usePolling'

type DiaryChoice = Pick<Diary, 'id' | 'name'>
type EntryChoice = Pick<Entry, 'id' | 'title'>

function today(): string {
  return new Date().toISOString().slice(0, 10)
}

/** "2 of 3 photos; the sender removed 1." from the link page's ?got=&of=, else null. */
function partialNote(got: string | null, of: string | null): string | null {
  const g = Number(got)
  const o = Number(of)
  if (!Number.isInteger(g) || !Number.isInteger(o) || g <= 0 || o <= g) return null
  return `${g} of ${o} photos; the sender removed ${o - g}.`
}

async function download(photo: ReceivedPhoto) {
  if (!photo.photo_id) return
  const blob = await api.photos.get(photo.photo_id, 'full')
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `photo-${(photo.taken_at ?? photo.received_at).slice(0, 10)}.jpg`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

interface CardProps {
  photo: ReceivedPhoto
  diaries: DiaryChoice[] | null
  onGone: (id: string) => void
}

function ReceivedCard({ photo, diaries, onGone }: CardProps) {
  const [adding, setAdding] = useState(false)
  const [diaryId, setDiaryId] = useState('')
  const [day, setDay] = useState((photo.taken_at ?? '').slice(0, 10) || today())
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
      {photo.taken_at && <p style={{ margin: 0 }}>{`Taken ${formatListDate(photo.taken_at.slice(0, 10))}`}</p>}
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
                        onClick={() => run(() => api.receivedPhotos.add(photo.id, { diary_id: chosen, entry_id: en.id }))}>
                        {en.title || 'Untitled entry'}
                      </button>
                    ))}
                    <button type="button" className="btn btn-secondary" disabled={busy}
                      onClick={() => run(() => api.receivedPhotos.add(photo.id, { diary_id: chosen, entry_date: day }))}>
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

function SharedWithYou() {
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()
  const search = useSearchParams()
  const [photos, setPhotos] = useState<ReceivedPhoto[] | null>(null)
  const [diaries, setDiaries] = useState<DiaryChoice[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!authLoading && !user) router.replace(`/login?next=${encodeURIComponent('/shared')}`)
  }, [user, authLoading, router])

  const signedIn = !!user
  const load = useCallback(async () => {
    try {
      setPhotos(await api.receivedPhotos.list())
    } catch {
      setError('Failed to load your photos.')
    }
  }, [])

  useEffect(() => {
    if (!signedIn) return
    let cancelled = false
    api.receivedPhotos.list()
      .then((list) => { if (!cancelled) setPhotos(list) })
      .catch(() => { if (!cancelled) setError('Failed to load your photos.') })
    api.diaries.list()
      .then((all) => setDiaries(all.filter((d) => d.role !== 'viewer').map(({ id, name }) => ({ id, name }))))
      .catch(() => setDiaries([]))
    return () => { cancelled = true }
  }, [signedIn])

  // New photos are copied in the background: look again until none is still being made.
  usePolling(load, 3000, signedIn && (photos ?? []).some((p) => p.status === 'processing'))

  if (authLoading || (signedIn && photos === null && !error)) return <div className="loading">Loading…</div>
  if (!user) return null

  const note = partialNote(search.get('got'), search.get('of'))

  return (
    <>
      <AppHeader />
      <div className="container" style={{ paddingTop: '1.5rem' }}>
        <h1 className="page-title">Photos sent to you</h1>
        {note && <p>{note}</p>}
        {error && <p className="error-message" role="alert">{error}</p>}
        {photos && photos.length === 0 && <p>Nothing here yet. Photos other parents send you appear here.</p>}
        {(photos ?? []).map((p) => (
          <ReceivedCard
            key={p.id}
            photo={p}
            diaries={diaries}
            onGone={(id) => setPhotos((cur) => (cur ?? []).filter((x) => x.id !== id))}
          />
        ))}
      </div>
    </>
  )
}

/** Photos other parents sent this account (tracker row 72). */
export default function SharedPage() {
  return (
    <Suspense fallback={<div className="loading">Loading…</div>}>
      <SharedWithYou />
    </Suspense>
  )
}

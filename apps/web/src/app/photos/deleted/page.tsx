'use client'

import { useEffect, useMemo, useState } from 'react'
import { useRouter } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import { PhotoDayGroup } from '@/components/PhotoDayGroup'
import { api, type DeletedPhoto, type RestoredPhotos } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { datesInZone, formatDate } from '@/lib/date'
import { limitMessage } from '@/lib/plan'

const DAY_MS = 86_400_000
const count = (n: number) => `${n} photo${n === 1 ? '' : 's'}`
const were = (n: number) => (n === 1 ? 'was' : 'were')

/** The server erases once a night, so the last day is "within a day". */
function whenErased(erasesAt: string): string {
  const days = Math.ceil((Date.parse(erasesAt) - Date.now()) / DAY_MS)
  return days > 1 ? `Erased in ${days} days` : 'Erased within a day'
}

function saidOf({ restored, already_there: there, gone, left_off: off }: RestoredPhotos): string {
  const said: string[] = []
  if (restored > 0) said.push(`Restored ${count(restored)}.`)
  if (off > 0) {
    said.push(
      `${off} ${off === 1 ? 'is' : 'are'} not back on an entry ${off === 1 ? 'it was' : 'they were'} on: the entry is full, or you can’t edit it any more.`,
    )
  }
  if (there > 0) said.push(`${count(there)} ${were(there)} already in your library, so nothing changed for ${there === 1 ? 'it' : 'them'}.`)
  if (gone > 0) said.push(`${count(gone)} ${were(gone)} already erased for good.`)
  return said.join(' ')
}

/** The photos you deleted in the last 30 days (row 156). */
export default function DeletedPhotosPage() {
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()
  const [photos, setPhotos] = useState<DeletedPhoto[] | null>(null)
  const [notLoaded, setNotLoaded] = useState(false)
  const [ticks, setTicks] = useState<ReadonlySet<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const [said, setSaid] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    if (!authLoading && !user) router.replace(`/login?next=${encodeURIComponent('/photos/deleted')}`)
  }, [user, authLoading, router])

  const signedIn = !!user
  useEffect(() => {
    if (!signedIn) return
    let gone = false
    api.photoLibrary.deleted().then(
      (list) => { if (!gone) setPhotos(list) },
      () => { if (!gone) setNotLoaded(true) },
    )
    return () => { gone = true }
  }, [signedIn])

  // Newest deleted first, as they come.
  const days = useMemo(() => {
    const dayOf = datesInZone()
    const byDay = new Map<string, DeletedPhoto[]>()
    for (const p of photos ?? []) {
      const day = dayOf(p.deleted_at!)
      byDay.set(day, [...(byDay.get(day) ?? []), p])
    }
    return [...byDay]
  }, [photos])

  if (!user) return null

  const chosen = (photos ?? []).filter((p) => ticks.has(p.id)).map((p) => p.id)
  const isChosen = new Set(chosen)

  async function restore() {
    setBusy(true)
    setError('')
    setSaid('')
    try {
      const answer = await api.photoLibrary.restore(chosen)
      setSaid(saidOf(answer))
      setTicks(new Set())
      setPhotos(await api.photoLibrary.deleted().catch(() => (photos ?? []).filter((p) => !isChosen.has(p.id))))
    } catch (e: unknown) {
      setError(`Nothing was restored. ${limitMessage(e) ?? 'Try again.'}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <AppHeader back={{ href: '/photos', label: '← Photo library' }} />
      <main className="container" style={{ paddingTop: '1.5rem' }}>
        <h1>Recently deleted</h1>
        {notLoaded && <p role="alert">Couldn’t load them. Reload the page to try again.</p>}
        {photos?.length === 0 && <p>Nothing here. A deleted photo stays here for 30 days.</p>}
        {photos && photos.length > 0 && (
          <p style={{ color: 'var(--text-muted)' }}>Only you see these. Tap the photos you want back. After 30 days they’re erased for good.</p>
        )}
        <div className="photo-lib">
          {days.map(([day, ofDay]) => {
            const clears = ofDay.every((p) => isChosen.has(p.id))
            // The one that goes first says it for its day.
            const first = ofDay.reduce((a, b) => (a.erases_at < b.erases_at ? a : b))
            return (
              <PhotoDayGroup
                key={day}
                day={day}
                name={`Deleted ${formatDate(day)} · ${whenErased(first.erases_at)}`}
                photos={ofDay}
                ticked={isChosen}
                word={clears ? 'Clear' : 'Select all'}
                wordDisabled={busy}
                onWord={() => {
                  setSaid('')
                  const ids = new Set(ofDay.map((p) => p.id))
                  setTicks(clears ? new Set(chosen.filter((id) => !ids.has(id))) : new Set([...chosen, ...ids]))
                }}
                isDisabled={() => busy}
                onPhoto={(id) => {
                  setSaid('')
                  setTicks(isChosen.has(id) ? new Set(chosen.filter((c) => c !== id)) : new Set([...chosen, id]))
                }}
                deleted
              />
            )
          })}
        </div>
        {(error || said || chosen.length > 0) && (
          <div className="photo-add-bar">
            {error && <p role="alert">{error}</p>}
            {said && <p role="status" className="success-message">{said}</p>}
            {chosen.length > 0 && (
              <button type="button" className="btn btn-primary" disabled={busy || chosen.length > 200} onClick={() => void restore()}>
                {busy ? 'Restoring…' : chosen.length > 200 ? 'You can restore 200 at a time' : chosen.length === 1 ? 'Restore photo' : `Restore ${chosen.length} photos`}
              </button>
            )}
          </div>
        )}
      </main>
    </>
  )
}

'use client'

import { useEffect, useState } from 'react'
import { api, type LibraryPhoto, type PhotoPlaces } from '../lib/api'
import { attachPhotos } from '../lib/attachPhotos'
import { dateInZone, formatDateRange } from '../lib/date'
import { libraryDays } from '../lib/photoDays'
import { limitMessage } from '../lib/plan'
import { useEscape } from '../lib/useEscape'

const PAUSE_MS = 300

export interface AddedPhotos {
  entryId: string
  /** null: an entry made just now. */
  title: string | null
  added: number
  /** No longer in the library. */
  missing: number
}

interface Props {
  photos: LibraryPhoto[]
  /** Entries made here already that got no photo yet: trying again must not make another. */
  made: ReadonlyMap<string, string>
  onMade: (key: string, entryId: string) => void
  onBack: () => void
  onAdded: (to: AddedPhotos) => void
  /** Only these went in; the others are still to do. */
  onSome: (ids: string[]) => void
}

/** The day most of them are of; the later one on a tie. */
function dayOfMost(photos: LibraryPhoto[]): string | null {
  const days = libraryDays(photos).filter((d) => d.day !== null)
  return days.reduce<(typeof days)[number] | null>((most, d) => (!most || d.photos.length > most.photos.length ? d : most), null)?.day ?? null
}

const monthDay = (day: string) => new Date(`${day}T00:00:00`).toLocaleDateString(undefined, { month: 'long', day: 'numeric' })

/** Where ticked library photos go: an entry near their day, one you look for, or a new one. */
export function AddLibraryPhotos({ photos, made, onMade, onBack, onAdded, onSome }: Props) {
  // The day they were ticked for: it doesn't move while some of them go in.
  const [near] = useState(() => dayOfMost(photos))
  const [words, setWords] = useState('')
  const [found, setFound] = useState<{ words: string; places: PhotoPlaces | null } | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const wanted = words.trim()
  useEscape(busy ? null : words ? () => setWords('') : onBack)

  useEffect(() => {
    let stale = false
    const ask = () =>
      api.photoLibrary.places(near, wanted).then(
        (places) => { if (!stale) setFound({ words: wanted, places }) },
        () => { if (!stale) setFound({ words: wanted, places: null }) },
      )
    const timer = wanted ? setTimeout(ask, PAUSE_MS) : void ask()
    return () => {
      stale = true
      clearTimeout(timer)
    }
  }, [near, wanted])

  async function add(entryId: string, title: string | null) {
    const ids = photos.map((p) => p.id)
    const { added, missing, failure } = await attachPhotos(entryId, ids)
    if (!failure) return onAdded({ entryId, title, added: added.length, missing: missing.length })
    const why = limitMessage(failure)
    setProblem(
      added.length > 0
        ? [`Added ${added.length} of ${ids.length} to ${title ?? 'the new entry'}. The rest are still ticked.`, why].filter(Boolean).join(' ')
        : (why ?? 'Couldn’t add them. They’re still ticked: try again.'),
    )
    if (added.length + missing.length > 0) onSome([...added, ...missing])
  }

  async function run(work: () => Promise<void>) {
    setBusy(true)
    setProblem(null)
    try {
      await work()
    } catch (e) {
      setProblem(limitMessage(e) ?? 'Couldn’t make a new entry. Try again.')
    } finally {
      setBusy(false)
    }
  }

  const addToNew = (diaryId: string) =>
    run(async () => {
      const day = near ?? dateInZone(new Date())
      const key = `${diaryId} ${day}`
      let id = made.get(key)
      if (!id) {
        id = (await api.entries.create(diaryId, { entry_date: day })).id
        onMade(key, id)
      }
      await add(id, null)
    })

  const places = found?.places
  const several = (places?.diaries.length ?? 0) > 1
  const newOne = near ? `New entry on ${monthDay(near)}` : 'New entry today'
  const nowhere = places && places.diaries.length === 0 && !found?.words
  return (
    <div role="group" aria-label="Add to an entry">
      {problem && <p role="alert" className="error-message">{problem}</p>}
      {nowhere ? (
        <p>There’s no diary you can add photos to.</p>
      ) : (
        <>
          <input
            type="search"
            className="entry-search"
            autoComplete="off"
            aria-label="Find an entry"
            placeholder="Find an entry"
            maxLength={200}
            value={words}
            onChange={(e) => setWords(e.target.value)}
          />
          {found && !places && <p role="alert">Couldn’t load your entries. Try again.</p>}
          <ul className="photo-places">
            {!wanted && places?.diaries.map((d) => (
              <li key={d.id}>
                <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void addToNew(d.id)}>
                  {several ? `${newOne} in ${d.name}` : newOne}
                </button>
              </li>
            ))}
            {places?.entries.map((e) => (
              <li key={e.id}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={busy || e.room === 0}
                  onClick={() => void run(() => add(e.id, e.title ?? formatDateRange(e.entry_date, e.entry_end_date)))}
                >
                  {e.title ?? '(no title)'}
                  <small>
                    {formatDateRange(e.entry_date, e.entry_end_date)}
                    {several && ` · ${e.diary_name}`}
                    {e.room === 0 && ' · No room for more photos'}
                  </small>
                </button>
              </li>
            ))}
          </ul>
          {places && found?.words && places.entries.length === 0 && <p>No entries found.</p>}
        </>
      )}
      <div className="photo-lib-actions">
        <button type="button" className="btn btn-secondary" disabled={busy} onClick={onBack}>
          {busy ? 'Adding…' : 'Back'}
        </button>
      </div>
    </div>
  )
}

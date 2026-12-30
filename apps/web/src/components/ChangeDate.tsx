import { useState } from 'react'
import { api, ApiError, type LibraryPhoto } from '../lib/api'
import { dateInZone, formatDate } from '../lib/date'
import { useEscape } from '../lib/useEscape'

/** The API takes this many at once. */
const MAX_AT_ONCE = 200
const FIRST_DAY = '1826-01-01' // the year of the first photograph
const BAD_DAY = 'Pick a day from 1826 until tomorrow.'

const clock = (iso: string) => new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })

function tomorrow(): string {
  const d = new Date()
  d.setDate(d.getDate() + 1)
  return dateInZone(d)
}

function problem(e: unknown): string {
  switch (e instanceof ApiError ? e.code : null) {
    case 'bad_day':
      return BAD_DAY
    case 'not_found':
      return 'Some of these photos aren’t in your library any more. Nothing was changed.'
    default:
      return 'Couldn’t change the date. Try again.'
  }
}

interface Props {
  photos: LibraryPhoto[]
  onBack: () => void
  /** What to say about it. */
  onChanged: (said: string) => void
  /** While it is being saved, going back would look like it wasn't. */
  onBusy?: (busy: boolean) => void
}

/** Another day for photos, or the one they came with (row 156). */
export function ChangeDate({ photos, onBack, onChanged, onBusy }: Props) {
  const one = photos.length === 1 ? photos[0] : null
  const days = new Set(photos.map((p) => p.taken_at && dateInZone(p.taken_at)))
  const dayNow = (days.size === 1 && [...days][0]) || ''
  const timeNow = one?.taken_at ? clock(one.taken_at) : ''
  const [day, setDay] = useState(dayNow)
  const [time, setTime] = useState(timeNow)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEscape(busy ? null : onBack)

  const changed = photos.filter((p) => p.date_changed)
  const over = photos.length - MAX_AT_ONCE
  // An empty time, or the one it has: it keeps its own, to the second.
  const newTime = one && time && time !== timeNow ? time : null

  async function go(change: () => Promise<void>, said: string) {
    setBusy(true)
    onBusy?.(true)
    setError('')
    try {
      await change()
    } catch (e: unknown) {
      setError(problem(e))
      setBusy(false)
      return
    } finally {
      onBusy?.(false)
    }
    onChanged(said)
  }

  function submit() {
    if (day < FIRST_DAY || day > tomorrow()) return setError(BAD_DAY)
    void go(
      () => api.photoLibrary.setDate(photos.map((p) => p.id), day, newTime),
      one ? `Moved to ${formatDate(day)}.` : `Moved ${photos.length} photos to ${formatDate(day)}.`,
    )
  }

  const itself = one?.date_changed && (one.own_taken_at ? `The photo itself says ${formatDate(dateInZone(one.own_taken_at))}.` : 'The photo itself has no date.')
  return (
    <div role="group" aria-label="Change date">
      {over > 0 ? (
        <p>{`You can change ${MAX_AT_ONCE} at a time. Untick ${over} to go on.`}</p>
      ) : (
        <>
          <div className="photo-date-fields">
            <label>
              Day
              <input type="date" value={day} min={FIRST_DAY} max={tomorrow()} disabled={busy} onChange={(e) => setDay(e.target.value)} />
            </label>
            {one && (
              <label>
                Time
                <input type="time" value={time} disabled={busy} onChange={(e) => setTime(e.target.value)} />
              </label>
            )}
          </div>
          {!one && <p>Each keeps its own time of day.</p>}
          {photos.some((p) => p.entries > 0) && <p>On an entry, photos are in the order they were taken, so {one ? 'it' : 'they'} may move there too.</p>}
          {itself && <p>{itself}</p>}
        </>
      )}
      {error && <p role="alert" className="error-message">{error}</p>}
      <div className="photo-lib-actions">
        {over <= 0 && (
          <button type="button" className="btn btn-primary" disabled={busy || !day || (day === dayNow && !newTime)} onClick={submit}>
            {busy ? 'Changing…' : one ? 'Change date' : `Change ${photos.length} dates`}
          </button>
        )}
        {over <= 0 && changed.length > 0 && (
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy}
            onClick={() => void go(
              () => api.photoLibrary.ownDate(changed.map((p) => p.id)),
              one ? 'The photo has its own date again.' : changed.length === 1 ? '1 photo has its own date again.' : `${changed.length} photos have their own dates again.`,
            )}
          >
            {one ? 'Use the photo’s own date' : 'Use their own dates'}
          </button>
        )}
        <button type="button" className="btn btn-secondary" disabled={busy} onClick={onBack}>
          Back
        </button>
      </div>
    </div>
  )
}

import { useEffect, useRef, useState, type KeyboardEvent, type SyntheticEvent } from 'react'
import Link from 'next/link'
import { api, type LibraryPhoto, type PhotoEntry } from '../lib/api'
import { dateInZone, formatDate, formatDateRange } from '../lib/date'
import { formatFileSize } from '../lib/plan'
import { ChangeDate } from './ChangeDate'

interface Props {
  photo: LibraryPhoto
  /** What to say about it. */
  onChanged: (said: string) => void
}

/** On the full-screen photo, in the library: when it was taken, how big it is, and which
 *  entries it is on (row 156). */
export function PhotoDetails({ photo, onChanged }: Props) {
  const [open, setOpen] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const keep = (e: SyntheticEvent) => e.stopPropagation() // the photo behind closes on a tap

  function close() {
    setOpen(false)
    button.current?.focus()
  }

  return (
    <div className="photo-details" onClick={keep} onTouchStart={keep} onTouchEnd={keep}>
      <button ref={button} type="button" className="btn btn-secondary" aria-expanded={open} onClick={() => setOpen(!open)}>
        Details
      </button>
      {open && <Panel key={photo.id} photo={photo} onChanged={onChanged} onClose={close} />}
    </div>
  )
}

function Panel({ photo, onChanged, onClose }: Props & { onClose: () => void }) {
  const [entries, setEntries] = useState<PhotoEntry[] | null | 'failed'>(null)
  const [changing, setChanging] = useState(false)
  const [said, setSaid] = useState('')
  const box = useRef<HTMLDivElement>(null)
  const saving = useRef(false)

  useEffect(() => {
    box.current?.focus()
    let gone = false
    api.photoLibrary.entriesOf(photo.id).then(
      (all) => { if (!gone) setEntries(all) },
      () => { if (!gone) setEntries('failed') },
    )
    return () => { gone = true }
  }, [photo.id])

  // What was pressed goes away or is switched off, and the focus with it: keep it in here.
  function change(now: boolean) {
    setSaid('')
    setChanging(now)
    box.current?.focus()
  }

  // The photo behind has these keys for itself: next, previous and close.
  function onKeyDown(e: KeyboardEvent) {
    if (!['ArrowLeft', 'ArrowRight', 'Escape'].includes(e.key)) return
    e.stopPropagation()
    if (e.key !== 'Escape' || saving.current) return
    if (changing) change(false)
    else onClose()
  }

  const at = photo.taken_at
  return (
    <div ref={box} role="group" aria-label="Details" tabIndex={-1} className="photo-details-panel" onKeyDown={onKeyDown}>
      <p>
        {at ? (
          <><strong>{formatDate(dateInZone(at))}</strong>, {new Date(at).toLocaleTimeString(undefined, { timeStyle: 'short' })}</>
        ) : (
          <strong>No date</strong>
        )}
      </p>
      <p role="status">{said}</p>
      {changing ? (
        <ChangeDate
          photos={[photo]}
          onBack={() => change(false)}
          onBusy={(busy) => {
            saving.current = busy
            if (busy) box.current?.focus()
          }}
          onChanged={(now) => {
            change(false)
            setSaid(now)
            onChanged(now)
          }}
        />
      ) : (
        <>
          {photo.date_changed && <p>You changed this date.</p>}
          {photo.bytes !== null && <p>{formatFileSize(photo.bytes)}</p>}
          {entries === 'failed' ? (
            <p role="alert">Couldn’t load the entries it is on.</p>
          ) : entries?.length === 0 ? (
            <p>Not on an entry you can open.</p>
          ) : entries && (
            <ul>
              {entries.map((e) => (
                <li key={e.id}>
                  <Link href={`/entries/${e.id}`}>{e.title ?? 'Untitled'}</Link>
                  <small>{formatDateRange(e.entry_date, e.entry_end_date)}{e.diary_name && ` · ${e.diary_name}`}</small>
                </li>
              ))}
            </ul>
          )}
          <div className="photo-lib-actions">
            <button type="button" className="btn btn-secondary" onClick={() => change(true)}>
              Change date
            </button>
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Close
            </button>
          </div>
        </>
      )}
    </div>
  )
}

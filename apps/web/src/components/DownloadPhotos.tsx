import { useEffect, useRef, useState } from 'react'
import { api, ApiError, type LibraryPhoto } from '../lib/api'
import { dateInZone } from '../lib/date'
import { formatFileSize } from '../lib/plan'
import { downloadFile, isAppleTouch, photoFile, savesByShareSheet } from '../lib/savePhoto'
import { useEscape } from '../lib/useEscape'

/** The API takes this many at once. */
const MAX_AT_ONCE = 200
/** An iPhone holds them all in memory for its share sheet. How much it can hold isn't measured. */
const MAX_SHARE = 20
const MAX_SHARE_MB = 200

interface Props {
  photos: LibraryPhoto[]
  onBack: () => void
  /** What to say about it. */
  onDone: (said: string) => void
  /** After onDone: the zip file didn't come after all. */
  onProblem: (said: string) => void
}

const count = (n: number) => `${n} photo${n === 1 ? '' : 's'}`

function problem(e: unknown): string {
  switch (e instanceof ApiError ? e.code : null) {
    case 'download_running':
      return 'Another download of yours is still running. Try again when it is done.'
    case 'not_found':
      return 'Some of these photos aren’t in your library any more.'
    default:
      return 'The download didn’t start. Try again.'
  }
}

/** Your own photos as you uploaded them (row 156; Andrew, 2026-12-30: the original files). */
export function DownloadPhotos({ photos, onBack, onDone, onProblem }: Props) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  /** For the share sheet: how many are here, then all of them. */
  const [got, setGot] = useState<number | null>(null)
  const [ready, setReady] = useState<File[] | null>(null)
  const open = useRef(true)
  useEffect(() => {
    open.current = true
    return () => { open.current = false }
  }, [])
  useEscape(busy ? null : onBack)

  const n = photos.length
  const over = n - MAX_AT_ONCE
  const heic = photos.filter((p) => p.mime_type === 'image/heic' || p.mime_type === 'image/heif').length
  const changed = photos.filter((p) => p.date_changed).length
  const apple = isAppleTouch()
  const bytes = photos.reduce((sum, p) => sum + (p.bytes ?? 0), 0)
  const toPhotos = apple && n <= MAX_SHARE && bytes <= MAX_SHARE_MB * 1_000_000

  const fetchOne = async (p: LibraryPhoto) => photoFile(await api.photos.original(p.id), p.taken_at && dateInZone(p.taken_at))

  async function download() {
    setBusy(true)
    setError('')
    try {
      if (n === 1 && !apple) {
        downloadFile(await fetchOne(photos[0]))
        onDone('Downloaded 1 photo.')
        return
      }
      const { ticket } = await api.photoLibrary.downloadTicket(photos.map((p) => p.id))
      api.photoLibrary.fetchZip(ticket, () => onProblem('The download didn’t start. Tick the photos and try again.'))
      onDone('Your zip file is on its way: look in your downloads.')
    } catch (e: unknown) {
      setError(problem(e))
      setBusy(false)
    }
  }

  async function getAll() {
    setError('')
    const files: File[] = []
    try {
      for (const p of photos) {
        setGot(files.length)
        files.push(await fetchOne(p))
        if (!open.current) return // they went back
      }
      if (savesByShareSheet(...files)) setReady(files)
      else setError('These can’t go straight to Photos. Download the zip file instead.')
    } catch {
      setError('Couldn’t get the photos. Try again.')
    } finally {
      setGot(null)
    }
  }

  function share(files: File[]) {
    // Not awaited: an iPhone can leave the promise hanging after "Save Images".
    navigator.share({ files }).catch((e: unknown) => {
      if (open.current && (e as { name?: string } | null)?.name !== 'AbortError') setError('That didn’t work. Try again, or download the zip file.')
    })
  }

  return (
    <div role="group" aria-label="Download photos">
      {over > 0 ? (
        <p>{`You can download ${MAX_AT_ONCE} at a time. Untick ${over} to go on.`}</p>
      ) : (
        <>
          <p>{count(n)}, {formatFileSize(bytes)}.</p>
          <p>These are your original files. Many say where and when they were taken.</p>
          {changed > 0 && <p>You changed the date of {changed}. The new date is in the file’s name; the photo itself still says the old one.</p>}
          {heic > 0 && <p>{heic} {heic === 1 ? 'is a HEIC file' : 'are HEIC files'}, as iPhones make them. Some computers need an extra program to open those.</p>}
          {apple && !toPhotos && <p>Up to {MAX_SHARE} photos and {MAX_SHARE_MB} MB at a time can go straight to Photos. A zip file goes to Files.</p>}
        </>
      )}
      <p role="status">{got !== null && `Getting photo ${got + 1} of ${n}…`}</p>
      {error && <p role="alert" className="error-message">{error}</p>}
      <div className="photo-lib-actions">
        {over <= 0 && toPhotos && (
          ready ? (
            <button type="button" className="btn btn-primary" onClick={() => share(ready)}>Ready: save {count(n)}</button>
          ) : (
            <button type="button" className="btn btn-primary" disabled={busy || got !== null} onClick={() => void getAll()}>Save to Photos</button>
          )
        )}
        {over <= 0 && (
          <button type="button" className={`btn ${toPhotos ? 'btn-secondary' : 'btn-primary'}`} disabled={busy || got !== null} onClick={() => void download()}>
            {busy ? 'Starting…' : toPhotos ? 'Download as a zip file' : n === 1 ? 'Download photo' : `Download ${count(n)}`}
          </button>
        )}
        <button type="button" className="btn btn-secondary" disabled={busy} onClick={onBack}>
          Back
        </button>
      </div>
    </div>
  )
}

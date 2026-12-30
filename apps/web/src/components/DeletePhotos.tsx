import { useState } from 'react'
import { api, type LibraryPhoto } from '../lib/api'
import { useEscape } from '../lib/useEscape'

/** The API takes this many at once. */
const MAX_DELETE = 200

/** What deleting them does, before it is done. */
export function deleteQuestion(photos: LibraryPhoto[]): string {
  const on = photos.filter((p) => p.entries > 0)
  const several = on.length > 1 || on.some((p) => p.entries > 1)
  const those = several ? 'those' : 'that'
  if (photos.length === 1) {
    const where = on.length === 0 ? '' : ` It is on ${several ? `${on[0].entries} entries` : 'an entry'}, and comes off ${those} too.`
    return `Delete this photo?${where} You can restore it for 30 days.`
  }
  const where =
    on.length === 0
      ? ''
      : on.length === photos.length
        ? ' They are on entries, and come off those too.'
        : on.length === 1
          ? ` 1 of them is on ${several ? 'entries' : 'an entry'}, and comes off ${those} too.`
          : ` ${on.length} of them are on entries, and come off those too.`
  return `Delete ${photos.length} photos?${where} You can restore them for 30 days.`
}

interface Props {
  photos: LibraryPhoto[]
  onKeep: () => void
  /** What to say about it. */
  onDeleted: (said: string) => void
}

/** The question before several photos go to Recently deleted (row 156). */
export function DeletePhotos({ photos, onKeep, onDeleted }: Props) {
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  useEscape(busy ? null : onKeep)
  const one = photos.length === 1
  const over = photos.length - MAX_DELETE

  async function go() {
    setBusy(true)
    setFailed(false)
    try {
      await api.photoLibrary.deleteAll(photos.map((p) => p.id))
    } catch {
      setFailed(true)
      setBusy(false)
      return
    }
    onDeleted(`Deleted ${photos.length} photo${one ? '' : 's'}.`)
  }

  return (
    <div role="group" aria-label="Delete photos">
      <p>{over > 0 ? `You can delete ${MAX_DELETE} at a time. Untick ${over} to go on.` : deleteQuestion(photos)}</p>
      {failed && <p role="alert" className="error-message">Couldn’t delete them. Nothing was deleted: try again.</p>}
      <div className="photo-lib-actions">
        {over <= 0 && (
          <button type="button" className="btn btn-danger" disabled={busy} onClick={() => void go()}>
            {busy ? 'Deleting…' : one ? 'Delete photo' : `Delete ${photos.length} photos`}
          </button>
        )}
        <button type="button" className="btn btn-secondary" disabled={busy} autoFocus onClick={onKeep}>
          {one ? 'Keep it' : 'Keep them'}
        </button>
      </div>
    </div>
  )
}

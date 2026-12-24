'use client'

import { useEffect, useRef, useState } from 'react'
import { api } from '@/lib/api'
import { downloadFile, photoFile, savesByShareSheet } from '@/lib/savePhoto'

/**
 * Saves the photo on screen. Give it `key={photoId}`: what it holds belongs to one photo.
 * The file is asked for on the tap, not before: the server makes it for each save.
 */
export function SavePhotoButton({ photoId, day }: { photoId: string; day?: string | null }) {
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  // Kept only while this photo is open, for a second tap on an iPhone.
  const ready = useRef<File | null>(null)
  const open = useRef(true)

  useEffect(() => {
    open.current = true
    return () => { open.current = false }
  }, [])

  /** Opens the share sheet. Not awaited: iOS can leave the promise hanging after "Save Image". */
  function share(file: File, straightFromTap: boolean) {
    navigator.share({ files: [file] }).catch((e: unknown) => {
      if (!open.current || (e as { name?: string } | null)?.name === 'AbortError') return // they closed the sheet
      // An iPhone opens the sheet only just after a tap, and the photo took longer than that.
      if (!straightFromTap) setNote('Ready. Tap Save again.')
      else downloadFile(file)
    })
  }

  async function save() {
    setNote('')
    if (ready.current) {
      share(ready.current, true)
      return
    }
    setBusy(true)
    try {
      const file = photoFile(await api.photos.copy(photoId), day)
      if (!open.current) return // closed or moved on: nothing should pop up now
      if (savesByShareSheet(file)) {
        ready.current = file
        share(file, false)
      } else {
        downloadFile(file)
      }
    } catch {
      if (open.current) setNote("Couldn't save the photo. Try again.")
    } finally {
      if (open.current) setBusy(false)
    }
  }

  return (
    <div className="photo-save" onClick={(e) => e.stopPropagation()}>
      <button type="button" className="btn btn-secondary" disabled={busy} onClick={save}>
        {busy ? 'Saving…' : 'Save'}
      </button>
      <p role="status">{note}</p>
    </div>
  )
}

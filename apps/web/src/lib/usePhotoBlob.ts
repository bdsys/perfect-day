'use client'
import { useEffect, useState } from 'react'
import { api, type PhotoKind } from './api'
import { takeTurn } from './thumbTurns'

type Loaded = { photoId: string; src: string | null; error: boolean }

/**
 * Fetches and decrypts one photo as an object URL, revoked when the photo changes or
 * the component goes away. Each result is tagged with its photo, so after a change the
 * caller sees "loading" in the same render, never the previous photo's revoked URL or
 * its error (tracker row 61).
 *
 * Nothing is kept for later on purpose: the server checks access each time a picture is
 * shown, so signing out or losing access takes effect at once.
 *
 * Thumbnails take turns (thumbTurns); anything bigger is what the person is looking at and
 * starts at once. `wanted: false` asks for nothing yet; a picture already here stays.
 */
export function usePhotoBlob(
  photoId: string,
  kind: PhotoKind,
  wanted = true,
): { src: string | null; error: boolean } {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const settled = loaded?.photoId === photoId
  const hold = !wanted && !settled

  useEffect(() => {
    if (hold) return
    let url: string | null = null
    let cancelled = false
    const load = () =>
      api.photos.get(photoId, kind).then((blob) => {
        if (cancelled) return
        url = URL.createObjectURL(blob)
        setLoaded({ photoId, src: url, error: false })
      }).catch(() => {
        if (!cancelled) setLoaded({ photoId, src: null, error: true })
      })
    const giveUp = kind === 'thumb' || kind === 'deleted' ? takeTurn(load) : undefined
    if (!giveUp) void load()
    return () => {
      cancelled = true
      giveUp?.()
      if (url) URL.revokeObjectURL(url)
    }
  }, [photoId, kind, hold])

  return settled ? { src: loaded.src, error: loaded.error } : { src: null, error: false }
}

'use client'
import { useEffect, useState } from 'react'
import { api } from './api'

type Loaded = { photoId: string; src: string | null; error: boolean }

/**
 * Fetches one guest photo's thumbnail as an object URL (like usePhotoBlob), revoked when
 * the photo changes or the component goes away. Results are tagged with their photo, so a
 * change shows "loading" at once, never the previous photo's revoked URL.
 */
export function useGuestPhotoBlob(photoId: string): { src: string | null; error: boolean } {
  const [loaded, setLoaded] = useState<Loaded | null>(null)

  useEffect(() => {
    let url: string | null = null
    let cancelled = false
    api.guestPhotos.image(photoId, 'thumb').then((blob) => {
      if (cancelled) return
      url = URL.createObjectURL(blob)
      setLoaded({ photoId, src: url, error: false })
    }).catch(() => {
      if (!cancelled) setLoaded({ photoId, src: null, error: true })
    })
    return () => {
      cancelled = true
      if (url) URL.revokeObjectURL(url)
    }
  }, [photoId])

  return loaded?.photoId === photoId ? { src: loaded.src, error: loaded.error } : { src: null, error: false }
}

'use client'

import { useEffect, useRef, useState } from 'react'
import { PhotoLightbox } from '@/components/PhotoLightbox'
import { usePhotoBlob } from '@/lib/usePhotoBlob'

function Picture({ photoId }: { photoId: string }) {
  const { src } = usePhotoBlob(photoId, 'screen')
  if (!src) return null
  // eslint-disable-next-line @next/next/no-img-element -- blob: URL from encrypted storage
  return <img src={src} alt="" draggable={false} />
}

/**
 * An entry's photos, one at a time, to swipe. A photo is fetched only when the card is near
 * the screen and the swipe reaches it: the server makes each one on request.
 */
export function FeedPhotos({ photoIds, label, day }: { photoIds: string[]; label: string; day?: string }) {
  const strip = useRef<HTMLDivElement>(null)
  const [near, setNear] = useState(false)
  const [shown, setShown] = useState(0)
  const [reached, setReached] = useState(0)
  const [open, setOpen] = useState<number | null>(null)

  useEffect(() => {
    if (near || !strip.current) return
    const observer = new IntersectionObserver(
      (seen) => {
        if (seen.some((s) => s.isIntersecting)) setNear(true)
      },
      { rootMargin: '400px' },
    )
    observer.observe(strip.current)
    return () => observer.disconnect()
  }, [near])

  function onScroll(e: React.UIEvent<HTMLDivElement>) {
    const { scrollLeft, clientWidth } = e.currentTarget
    if (!clientWidth) return
    const at = scrollLeft / clientWidth
    setShown(Math.round(at))
    // The next photo starts loading as soon as a sliver of it shows.
    setReached((r) => Math.max(r, Math.ceil(at - 0.01)))
  }

  return (
    <div className="feed-photos">
      <div className="feed-strip" data-testid="feed-strip" ref={strip} onScroll={onScroll}>
        {photoIds.map((id, i) => (
          <button
            key={id}
            type="button"
            className="feed-photo"
            aria-label={`${label}, photo ${i + 1} of ${photoIds.length}`}
            onClick={() => setOpen(i)}
          >
            {near && i <= reached && <Picture photoId={id} />}
          </button>
        ))}
      </div>
      {photoIds.length > 1 && (
        <p className="feed-photo-count">{`${Math.min(shown, photoIds.length - 1) + 1} of ${photoIds.length}`}</p>
      )}
      {open !== null && (
        <PhotoLightbox photoIds={photoIds} index={open} onIndexChange={setOpen} onClose={() => setOpen(null)} day={day} />
      )}
    </div>
  )
}

'use client'
import { useEffect, useRef, useState, type RefObject } from 'react'

/** True once the element has come near the screen, and from then on. For photos: the server makes each one on request. */
export function useNearScreen<T extends HTMLElement>(): [RefObject<T | null>, boolean] {
  const ref = useRef<T>(null)
  const [near, setNear] = useState(false)

  useEffect(() => {
    if (near || !ref.current) return
    const observer = new IntersectionObserver(
      (seen) => {
        if (seen.some((s) => s.isIntersecting)) setNear(true)
      },
      { rootMargin: '400px' },
    )
    observer.observe(ref.current)
    return () => observer.disconnect()
  }, [near])

  return [ref, near]
}

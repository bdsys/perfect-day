'use client'
import { useEffect, useRef, useState, type RefObject } from 'react'

/** True once the element has come near the screen, and from then on. For photos: the server makes each one on request. Not *on*: not watched. */
export function useNearScreen<T extends HTMLElement>(on = true): [RefObject<T | null>, boolean] {
  const ref = useRef<T>(null)
  const [near, setNear] = useState(false)

  useEffect(() => {
    if (!on || near || !ref.current) return
    const observer = new IntersectionObserver(
      (seen) => {
        if (seen.some((s) => s.isIntersecting)) setNear(true)
      },
      { rootMargin: '400px' },
    )
    observer.observe(ref.current)
    return () => observer.disconnect()
  }, [on, near])

  return [ref, near]
}

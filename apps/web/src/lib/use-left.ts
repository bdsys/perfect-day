import { useEffect, useRef, type RefObject } from 'react'

/** True once the page is left: what was still being waited for must not take the person elsewhere. */
export function useLeft(): RefObject<boolean> {
  const left = useRef(false)
  useEffect(() => {
    left.current = false // React may run effects twice
    return () => { left.current = true }
  }, [])
  return left
}

import { useCallback, useEffect, useRef } from 'react'

/** The same function at every render, which does what the latest one does. For what is only
 *  drawn again when something it was given changes. */
export function useStable<A extends unknown[]>(fn: (...args: A) => void): (...args: A) => void {
  const latest = useRef(fn)
  useEffect(() => {
    latest.current = fn
  })
  return useCallback((...args: A) => latest.current(...args), [])
}

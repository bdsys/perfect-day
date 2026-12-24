'use client'
import { useEffect, useEffectEvent } from 'react'

/**
 * Runs *fn* when the person comes back to this tab or app. A page can lie open for days, and
 * meanwhile an entry on it may have been made "just for us" or deleted.
 */
export function useOnReturn(fn: () => void): void {
  const onReturn = useEffectEvent(() => {
    if (document.visibilityState === 'visible') fn()
  })
  useEffect(() => {
    const listener = () => onReturn()
    document.addEventListener('visibilitychange', listener)
    return () => document.removeEventListener('visibilitychange', listener)
  }, [])
}

import { useSyncExternalStore } from 'react'
import { useAuth } from '@/lib/auth-context'

const LESS_MOTION = '(prefers-reduced-motion: reduce)'
const query = () => (typeof window.matchMedia === 'function' ? window.matchMedia(LESS_MOTION) : null)

function onChange(tell: () => void) {
  const q = query()
  q?.addEventListener('change', tell)
  return () => q?.removeEventListener('change', tell)
}

/**
 * Whether GIFs show by themselves (row 158). Only when the server says this person's switch is
 * on: KLIPY learns their internet address. And not on a device that asks for less motion.
 */
export function useShowGifs(): boolean {
  const { user } = useAuth()
  const less = useSyncExternalStore(onChange, () => query()?.matches ?? false, () => true)
  return user?.show_gifs === true && !less
}

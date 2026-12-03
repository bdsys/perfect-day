import { useSyncExternalStore } from 'react'

/** Light or dark. The choice is kept in this browser; a signed-in person's account has its own copy. */
export const THEMES = ['system', 'light', 'dark'] as const
export type Theme = (typeof THEMES)[number]
export type ShownTheme = 'light' | 'dark'

export const THEME_KEY = 'pd-theme'
const DARK_DEVICE = '(prefers-color-scheme: dark)'

/**
 * Runs in the page head, before anything is drawn, so a dark choice never flashes white.
 * Must match shownTheme() below.
 */
export const THEME_SCRIPT = `(function(){var t=null;try{t=localStorage.getItem('${THEME_KEY}')}catch(e){}var d=t==='dark'||(t!=='light'&&!!window.matchMedia&&matchMedia('${DARK_DEVICE}').matches);document.documentElement.setAttribute('data-theme',d?'dark':'light')})()`

export function isTheme(v: unknown): v is Theme {
  return (THEMES as readonly unknown[]).includes(v)
}

// Set once the choice is known here, so it works for this page even when storage is blocked.
let current: Theme | null = null
const listeners = new Set<() => void>()

export function getTheme(): Theme {
  if (current) return current
  try {
    const stored = localStorage.getItem(THEME_KEY)
    if (isTheme(stored)) return stored
  } catch {
    // storage blocked: follow the device
  }
  return 'system'
}

function deviceQuery(): MediaQueryList | null {
  return typeof window.matchMedia === 'function' ? window.matchMedia(DARK_DEVICE) : null
}

function shownTheme(): ShownTheme {
  const theme = getTheme()
  if (theme !== 'system') return theme
  return deviceQuery()?.matches ? 'dark' : 'light'
}

function apply() {
  document.documentElement.setAttribute('data-theme', shownTheme())
  listeners.forEach((l) => l())
}

export function setTheme(theme: Theme): void {
  current = theme
  try {
    localStorage.setItem(THEME_KEY, theme)
  } catch {
    // storage blocked: the choice lasts until the page is reloaded
  }
  apply()
}

function onDeviceChange() {
  apply()
}

function onStorage(e: StorageEvent) {
  // A null key means everything was cleared.
  if (e.key !== null && e.key !== THEME_KEY) return
  current = isTheme(e.newValue) ? e.newValue : 'system'
  apply()
}

let device: MediaQueryList | null = null

/** Follow the device and other tabs, and hear of every change, until the returned function is called. */
export function watchTheme(listener: () => void): () => void {
  if (listeners.size === 0) {
    device = deviceQuery()
    // Safari before 14 has no addEventListener here: it keeps the theme it loaded with.
    device?.addEventListener?.('change', onDeviceChange)
    window.addEventListener('storage', onStorage)
  }
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
    if (listeners.size > 0) return
    device?.removeEventListener?.('change', onDeviceChange)
    device = null
    window.removeEventListener('storage', onStorage)
  }
}

export function useTheme(): { theme: Theme; shown: ShownTheme } {
  const theme = useSyncExternalStore(watchTheme, getTheme, () => 'system' as const)
  const shown = useSyncExternalStore(watchTheme, shownTheme, () => 'light' as const)
  return { theme, shown }
}

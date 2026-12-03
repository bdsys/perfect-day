import { useRef, useState } from 'react'
import { api } from './api'
import { getTheme, setTheme, type Theme } from './theme'

/**
 * Changes the theme at once and saves it to the account. Saves go one at a time, and
 * the last choice wins. If a save fails, the last saved choice comes back.
 */
export function useAccountTheme(): { choose: (theme: Theme) => void; failed: boolean } {
  const [failed, setFailed] = useState(false)
  const wanted = useRef<Theme | null>(null)
  const saving = useRef(false)

  async function save(saved: Theme) {
    saving.current = true
    try {
      while (wanted.current !== null && wanted.current !== saved) {
        const next: Theme = wanted.current
        await api.auth.updateProfile({ theme: next })
        saved = next
      }
    } catch {
      setFailed(true)
    } finally {
      saving.current = false
      wanted.current = null
      // Also undoes an older profile read that landed meanwhile.
      if (getTheme() !== saved) setTheme(saved)
    }
  }

  function choose(theme: Theme) {
    const before = getTheme()
    setFailed(false)
    wanted.current = theme
    setTheme(theme)
    if (!saving.current) void save(before)
  }

  return { choose, failed }
}

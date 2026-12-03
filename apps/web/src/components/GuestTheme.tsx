'use client'

import ThemeChoice from '@/components/ThemeChoice'
import { useAuth } from '@/lib/auth-context'
import { setTheme, useTheme } from '@/lib/theme'

/** Guests have no profile, so their choice lives at the bottom of the page and stays in their browser. */
export default function GuestTheme() {
  const { user, loading } = useAuth()
  const { theme } = useTheme()
  if (loading || user) return null
  return (
    <footer className="container guest-theme">
      <h2 id="guest-appearance-h">Appearance</h2>
      <ThemeChoice labelledBy="guest-appearance-h" value={theme} onChange={setTheme} />
    </footer>
  )
}

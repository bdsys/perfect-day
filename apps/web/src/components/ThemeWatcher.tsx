'use client'

import { useTheme } from '@/lib/theme'

/** On every page: keeps following the device and other tabs, even where nothing shows the choice. */
export default function ThemeWatcher() {
  useTheme()
  return null
}

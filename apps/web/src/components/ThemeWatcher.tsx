'use client'

import { useLayoutEffect } from 'react'
import { applyTheme, useTheme } from '@/lib/theme'

/** On every page: keeps following the device and other tabs, even where nothing shows the choice. */
export default function ThemeWatcher() {
  useTheme()
  // If something changed the page before React started, React builds <html> again and drops
  // data-theme. A layout effect puts it back before the page is drawn.
  useLayoutEffect(() => applyTheme(), [])
  return null
}

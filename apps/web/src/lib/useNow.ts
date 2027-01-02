'use client'
import { useEffect, useState } from 'react'
import { useOnReturn } from './useOnReturn'

/** The time, for words like "tomorrow": a page can lie open until the next day. */
export function useNow(): Date {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 60_000)
    return () => clearInterval(timer)
  }, [])
  useOnReturn(() => setNow(new Date()))
  return now
}

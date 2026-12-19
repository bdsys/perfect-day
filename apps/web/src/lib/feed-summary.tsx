'use client'

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { usePathname } from 'next/navigation'
import { api, type FeedSummary } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'

/** An answer younger than this is good enough for a page change or coming back to the tab. */
const STALE_MS = 30_000

interface FeedSummaryState {
  /** New entries, where to land, own diaries; null until known. */
  summary: FeedSummary | null
  /** The last question got no answer. Pages work without one; they only lose the count. */
  failed: boolean
  /** The page being shown, for the header's current link. */
  pathname: string | null
  /** Asks now, whatever the age of the last answer. Null when there is no answer. */
  refresh: () => Promise<FeedSummary | null>
}

const FeedSummaryContext = createContext<FeedSummaryState>({
  summary: null,
  failed: false,
  pathname: null,
  refresh: async () => null,
})

interface Answer {
  userId: string
  summary: FeedSummary | null
  failed: boolean
}

/**
 * Row 121: one small answer (the unseen count, where to land, own diaries) shared by the
 * header, the landing page and the Feed, so a page change doesn't cost a call each time.
 */
export function FeedSummaryProvider({ children }: { children: React.ReactNode }) {
  const { user } = useAuth()
  const userId = user?.id ?? null
  const pathname = usePathname()
  const [answer, setAnswer] = useState<Answer | null>(null)
  // Only the latest question's answer counts: an older one may predate what was just seen.
  const question = useRef(0)
  const asked = useRef<{ userId: string; at: number } | null>(null)

  const refresh = useCallback(async () => {
    if (!userId) return null
    const mine = ++question.current
    asked.current = { userId, at: Date.now() }
    try {
      const summary = await api.feed.summary()
      if (mine === question.current) setAnswer({ userId, summary, failed: false })
      return summary
    } catch {
      if (mine === question.current) setAnswer({ userId, summary: null, failed: true })
      return null
    }
  }, [userId])

  // Guest pages (/p/, /s/) show no header count, and / asks for itself before it lands.
  const quiet = !userId || pathname === '/' || !!pathname?.match(/^\/[ps]\//)

  useEffect(() => {
    if (quiet) return
    function askIfOld() {
      if (document.visibilityState === 'hidden') return
      const last = asked.current
      if (last && last.userId === userId && Date.now() - last.at < STALE_MS) return
      void refresh()
    }
    askIfOld()
    document.addEventListener('visibilitychange', askIfOld)
    return () => document.removeEventListener('visibilitychange', askIfOld)
  }, [quiet, userId, pathname, refresh])

  const value = useMemo(() => {
    const current = answer && answer.userId === userId ? answer : null
    return { summary: current?.summary ?? null, failed: current?.failed ?? false, pathname, refresh }
  }, [answer, userId, pathname, refresh])

  return <FeedSummaryContext.Provider value={value}>{children}</FeedSummaryContext.Provider>
}

export function useFeedSummary() {
  return useContext(FeedSummaryContext)
}

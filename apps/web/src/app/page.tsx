'use client'

import { useEffect } from 'react'
import { useRouter } from 'next/navigation'
import { useAuth } from '@/lib/auth-context'
import { useFeedSummary } from '@/lib/feed-summary'

/** How long to wait for the server to say where to land. */
export const LANDING_WAIT_MS = 5_000

/**
 * Where signing in and the logo lead (row 121): the diaries for anyone who owns one, the
 * Feed for someone who only has diaries shared with them. The server decides which;
 * the diaries when it can't say, or not in time.
 */
export default function Home() {
  const { user, loading } = useAuth()
  const { refresh } = useFeedSummary()
  const router = useRouter()

  useEffect(() => {
    if (loading) return
    if (!user) {
      router.replace('/login')
      return
    }
    let done = false
    function land(on: string) {
      if (done) return
      done = true
      clearTimeout(timer)
      router.replace(on)
    }
    const timer = setTimeout(() => land('/diaries'), LANDING_WAIT_MS)
    void refresh().then((summary) => land(summary?.home ?? '/diaries'))
    return () => {
      done = true
      clearTimeout(timer)
    }
  }, [user, loading, refresh, router])

  return <div className="loading">Loading…</div>
}

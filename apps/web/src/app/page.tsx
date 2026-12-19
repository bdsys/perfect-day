'use client'

import { useEffect } from 'react'
import { useRouter } from 'next/navigation'
import { useAuth } from '@/lib/auth-context'
import { useFeedSummary } from '@/lib/feed-summary'

/**
 * Where signing in and the logo lead (row 121): the diaries for anyone who owns one, the
 * Feed for someone who only has diaries shared with them. The server decides which.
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
    let cancelled = false
    void refresh().then((summary) => {
      if (!cancelled) router.replace(summary?.home ?? '/diaries')
    })
    return () => {
      cancelled = true
    }
  }, [user, loading, refresh, router])

  return <div className="loading">Loading…</div>
}

'use client'

import { useEffect } from 'react'
import { useRouter } from 'next/navigation'
import { useAuth } from '@/lib/auth-context'
import { useFeedSummary } from '@/lib/feed-summary'
import { markSignedIn } from '@/lib/signedInMark'

/** How long to wait for the server to say where to land. */
export const LANDING_WAIT_MS = 5_000

/**
 * What / shows. Signed in, it leads where signing in and the logo lead (row 121): the
 * diaries for anyone who owns one, the Feed for someone who only has diaries shared with
 * them. The server decides which; the diaries when it can't say, or not in time. Everyone
 * else sees `children`, the public page (row 35).
 *
 * The server can't tell who is signed in, so it always sends the public page. Where someone
 * was signed in before, globals.css shows "Loading…" in its place until we know.
 */
export function HomeGate({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth()
  const { refresh } = useFeedSummary()
  const router = useRouter()

  useEffect(() => {
    if (loading) return
    markSignedIn(!!user)
    if (!user) return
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

  if (user) return <div className="loading">Loading…</div>
  return (
    <>
      <div className="loading home-waiting">Loading…</div>
      <div className="home-public">{children}</div>
    </>
  )
}

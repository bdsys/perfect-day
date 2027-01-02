'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import { FeedCard } from '@/components/FeedCard'
import { OnThisDayCard, useOnThisDay } from '@/components/OnThisDayCard'
import { PeoplePictures } from '@/components/PersonAvatar'
import { LastLookedNote } from '@/components/LastLookedNote'
import { SharingSoon } from '@/components/SharingSoon'
import { PhoneNoticesInvite } from '@/components/PhoneNotices'
import { api, type FeedEntry, type FeedPage as FeedPageOut, type FeedSummary } from '@/lib/api'
import { stillThere } from '@/lib/entryAudience'
import { useAuth } from '@/lib/auth-context'
import { useFeedSummary } from '@/lib/feed-summary'
import { useOnReturn } from '@/lib/useOnReturn'

interface Loaded {
  entries: FeedEntry[]
  cursor: string | null
  newIds: string[]
  newPhotos: Record<string, number>
  hasShared: boolean
}

/** What the Feed is for, until someone shares a diary: how sharing works, and their own. */
function NothingShared({ own }: { own: FeedSummary['own_diaries'] }) {
  return (
    <div className="card feed-empty">
      <h2>Diaries shared with you show up here</h2>
      <p>When family or friends share a diary with you, their new entries and photos land on this page.</p>
      <ol>
        <li>They open their diary, tap Share and enter your email.</li>
        <li>They send you the link it makes.</li>
        <li>You open the link and sign in. That’s it.</li>
      </ol>
      <p>It’s private: only people the owner invites can see a diary.</p>
      {own.length > 0 && (
        <>
          <h3>Want family to see yours?</h3>
          {own.length === 1 ? (
            <Link href={`/diaries/${own[0].id}/sharing`} className="btn btn-primary">{`Share ${own[0].name}`}</Link>
          ) : (
            <Link href="/diaries" className="btn btn-primary">Share one of your diaries</Link>
          )}
        </>
      )}
    </div>
  )
}

/** Published entries from the diaries other people share with you, newest first (row 121). */
export default function FeedPage() {
  const { user, loading: authLoading } = useAuth()
  const { summary, refresh } = useFeedSummary()
  const router = useRouter()
  const [feed, setFeed] = useState<Loaded | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  // The counter was cleared for what is on screen, so a count now means newer entries.
  const [cleared, setCleared] = useState(false)
  const [newerFailed, setNewerFailed] = useState(false)
  const userId = user?.id
  const onThisDay = useOnThisDay(userId ? 'feed' : null)

  /** Shows the first page and clears the counter for it. False when it can't be loaded. */
  const showFirst = useCallback(async () => {
    let page: FeedPageOut
    try {
      page = await api.feed.list()
    } catch {
      return false
    }
    setFeed({
      entries: page.entries,
      cursor: page.next_cursor,
      newIds: page.new_entry_ids ?? [],
      newPhotos: page.new_photo_counts ?? {},
      hasShared: page.has_shared_diaries,
    })
    setError(null)
    setNewerFailed(false)
    setCleared(false)
    void api.feed.seen(page.as_of).then(refresh).then(
      () => setCleared(true),
      () => {}, // Only the counter stays up; the next visit clears it.
    )
    return true
  }, [refresh])

  const loadFirst = useCallback(async () => {
    if (!(await showFirst())) setError('The Feed could not be loaded.')
  }, [showFirst])

  async function showNewer() {
    if (await showFirst()) window.scrollTo(0, 0) // they are at the top
    else setNewerFailed(true)
  }

  useEffect(() => {
    if (authLoading) return
    if (!userId) {
      router.replace('/login')
      return
    }
    void Promise.resolve().then(loadFirst)
  }, [authLoading, userId, router, loadFirst])

  // Back on this page: take away what is no longer for this person. Nothing is added or
  // marked seen, so the page doesn't jump; new entries have their own button.
  useOnReturn(() => {
    if (!userId || !feed || feed.entries.length === 0) return
    api.feed.newest().then(
      (page) =>
        setFeed((cur) => cur && { ...cur, entries: stillThere(cur.entries, page.entries, page.next_cursor !== null) }),
      () => {},
    )
  })

  async function whileBusy(work: () => Promise<void>) {
    setBusy(true)
    try {
      await work()
    } finally {
      setBusy(false)
    }
  }

  async function loadOlder(cursor: string) {
    try {
      const page = await api.feed.list(cursor)
      setFeed((cur) => {
        if (!cur) return cur
        // An entry published again between two pages would come twice.
        const have = new Set(cur.entries.map((e) => e.id))
        return {
          ...cur,
          entries: [...cur.entries, ...page.entries.filter((e) => !have.has(e.id))],
          cursor: page.next_cursor,
        }
      })
      setError(null)
    } catch {
      setError('Older entries could not be loaded. Try again.')
    }
  }

  if (authLoading || (userId && !feed && !error)) return <div className="loading">Loading…</div>
  if (!userId) return null

  const waiting = cleared ? (summary?.new_entries ?? 0) : 0
  const photosWaiting = (summary?.new_photo_entries ?? 0) > 0

  return (
    <>
      <AppHeader />
      <main className="container feed">
        <h1 className="visually-hidden">Feed</h1>
        <SharingSoon />
        {waiting > 0 && (
          <div className="feed-newer">
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => whileBusy(showNewer)}>
              {photosWaiting ? 'Show what’s new' : `Show ${waiting} new ${waiting === 1 ? 'entry' : 'entries'}`}
            </button>
            {newerFailed && <p className="error-message" role="alert">They could not be loaded. Try again.</p>}
          </div>
        )}
        {feed?.hasShared && <LastLookedNote />}
        {feed?.hasShared && <PhoneNoticesInvite />}
        {feed && <OnThisDayCard found={onThisDay} showDiary />}
        {feed && (
          <PeoplePictures>
            {feed.entries.map((e) => (
              <FeedCard key={e.id} entry={e} isNew={feed.newIds.includes(e.id)} newPhotos={feed.newPhotos[e.id]} />
            ))}
          </PeoplePictures>
        )}
        {feed && feed.entries.length === 0 && (
          feed.hasShared
            ? <div className="empty-state"><p>No entries yet. New ones will show up here.</p></div>
            : <NothingShared own={summary?.own_diaries ?? []} />
        )}
        {error && <p className="error-message" role="alert">{error}</p>}
        {!feed && (
          <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => whileBusy(loadFirst)}>
            Try again
          </button>
        )}
        {feed?.cursor && (
          <div className="feed-older">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={busy}
              onClick={() => whileBusy(() => loadOlder(feed.cursor!))}
            >
              {busy ? 'Loading…' : 'Load older entries'}
            </button>
          </div>
        )}
      </main>
    </>
  )
}

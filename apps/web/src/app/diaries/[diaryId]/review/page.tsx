'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { useParams, useRouter } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import { DraftCard, hasStory, type ReviewItem } from '@/components/DraftCard'
import { api, ApiError, type Entry, type WaitingDrafts } from '@/lib/api'
import { audienceLine } from '@/lib/audience'
import { useAuth } from '@/lib/auth-context'
import { useFeedSummary } from '@/lib/feed-summary'
import { readOnlyBanner } from '@/lib/plan'
import { onShowDrafts } from '@/lib/talk'
import { sharesItself } from '@/lib/selfShare'
import { useOnReturn } from '@/lib/useOnReturn'
import { usePolling } from '@/lib/usePolling'

const AI_STATUS_POLL_MS = 3000
const MAX_POLL_FAILURES = 5
// A card folds into one line when it is dealt with, and the next one moves up under the thumb.
const REST_MS = 700

type About = Omit<WaitingDrafts, 'entries' | 'next_cursor'>

const waiting = (item: ReviewItem) => item.state === 'waiting'

/** The cards on screen plus what the server lists. A card being read is left as it is. */
function merge(items: ReviewItem[], listed: Entry[]): ReviewItem[] {
  const fresh = new Map(listed.map((e) => [e.id, e]))
  const kept = items.map((item) => {
    const entry = fresh.get(item.entry.id)
    fresh.delete(item.entry.id)
    // Dealt with here, and a draft again since (a co-parent unpublished it).
    return entry && !waiting(item) ? { entry, state: 'waiting' as const, note: null } : item
  })
  return [...kept, ...[...fresh.values()].map((entry) => ({ entry, state: 'waiting' as const, note: null }))]
}

/** Every waiting draft of a diary, in full, to publish one after another. */
export default function ReviewDraftsPage() {
  const { diaryId } = useParams<{ diaryId: string }>()
  const { user, loading: authLoading } = useAuth()
  const { refresh: refreshCount } = useFeedSummary()
  const router = useRouter()
  const [items, setItems] = useState<ReviewItem[]>([])
  const [about, setAbout] = useState<About | null>(null)
  const [cursor, setCursor] = useState<string | null>(null)
  const [looking, setLooking] = useState(true)
  const [error, setError] = useState('')
  const [resting, setResting] = useState(false)
  const [aiFailures, setAiFailures] = useState(0)
  // The latest cards, for work that finishes after the render that started it.
  const latest = useRef<ReviewItem[]>([])
  const restTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const polling = useRef(false)
  const userId = user?.id

  const update = useCallback((change: (items: ReviewItem[]) => ReviewItem[]) => {
    latest.current = change(latest.current)
    setItems(latest.current)
  }, [])

  /** Row 100: the drafts are no longer new for this person. If it fails, only a count stays up. */
  const markSeen = useCallback(
    () => api.entries.markDraftsSeen(diaryId).then(() => { void refreshCount() }).catch(() => {}),
    [diaryId, refreshCount],
  )

  /** Marks before it lists, so a draft finishing in between is shown, not lost. */
  const look = useCallback(async (after?: string) => {
    setLooking(true)
    setError('')
    try {
      await markSeen()
      const { entries, next_cursor, ...rest } = await api.entries.waitingDrafts(diaryId, after)
      update((current) => merge(current, entries))
      setCursor(next_cursor)
      setAbout(rest)
    } catch (e: unknown) {
      setError(e instanceof ApiError && e.status === 404
        ? "This page isn't available. Only people who can edit the diary can see its drafts."
        : 'The drafts could not be loaded. Try again.')
    } finally {
      setLooking(false)
    }
  }, [diaryId, markSeen, update])

  useEffect(() => {
    if (!authLoading && !userId) router.replace('/login')
  }, [authLoading, userId, router])

  useEffect(() => {
    if (!userId) return
    void Promise.resolve().then(() => look()).then(() => {
      // Back from editing a draft: to that draft.
      const id = window.location.hash.slice(1)
      if (id.startsWith('draft-')) requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ block: 'start' }))
    })
  }, [userId, look])

  // Back on this page, maybe the next day: which of them share themselves now, and which have
  // (row 169). The text someone is reading stays; Publish notices if it changed.
  const lookAtSharing = useCallback(async () => {
    const rules = latest.current.filter((i) => waiting(i) && i.entry.self_share && i.entry.self_share.state !== 'off')
    if (rules.length === 0) return
    const { entries } = await api.entries.waitingDrafts(diaryId)
    const fresh = new Map(entries.map((e) => [e.id, e]))
    const missing = rules.filter((i) => !fresh.has(i.entry.id) && sharesItself(i.entry.self_share))
    for (const e of await Promise.all(missing.map((i) => api.entries.get(i.entry.id).catch(() => null)))) {
      if (e) fresh.set(e.id, e)
    }
    update((current) => current.map((item) => {
      const now = fresh.get(item.entry.id)
      if (!now || !waiting(item)) return item
      if (now.status !== 'draft') return { entry: now, state: 'published', note: null }
      return { ...item, entry: { ...item.entry, self_share: now.self_share } }
    }))
  }, [diaryId, update])
  useOnReturn(() => void lookAtSharing().catch(() => {}))

  // The bell, tapped while this page is open: bring in what is new.
  useEffect(() => onShowDrafts(diaryId, () => void look()), [diaryId, look])

  useEffect(() => () => clearTimeout(restTimer.current), [])

  const change = useCallback((id: string, what: Partial<ReviewItem>) => {
    update((current) => current.map((item) => (item.entry.id === id ? { ...item, ...what } : item)))
    setResting(true)
    clearTimeout(restTimer.current)
    restTimer.current = setTimeout(() => setResting(false), REST_MS)
    // Nothing left here: ask whether that is all, rather than assume it.
    if (!latest.current.some(waiting)) void look()
  }, [look, update])

  const beingWritten = items.some((item) => waiting(item) && item.entry.ai_status)
  const pollAi = useCallback(async () => {
    if (polling.current) return
    polling.current = true
    try {
      const statuses = await api.entries.aiStatus(diaryId)
      const pending = latest.current.filter((item) => waiting(item) && item.entry.ai_status).map((item) => item.entry)
      const done = pending.filter((e) => !statuses[e.id])
      const results = await Promise.allSettled(done.map((e) => api.entries.get(e.id)))
      const finished = new Map(done.map((e, i) => [e.id, results[i]]))
      update((current) => current.map((item): ReviewItem => {
        const { entry } = item
        if (!waiting(item) || !entry.ai_status) return item
        const result = finished.get(entry.id)
        if (!result) return { ...item, entry: { ...entry, ai_status: statuses[entry.id] ?? entry.ai_status } }
        if (result.status === 'rejected') {
          // Gone (its event was cancelled, or someone deleted it). Anything else is asked again.
          const gone = result.reason instanceof ApiError && result.reason.status === 404
          return gone ? { ...item, state: 'gone' } : item
        }
        const now = result.value
        if (now.status !== 'draft') return { entry: now, state: 'published', note: null }
        if (!hasStory(entry)) return { entry: now, state: 'waiting', note: null }
        // They may be reading it: say there is a newer one, don't swap it under them.
        const same = now.review_version === entry.review_version
        return { ...item, entry: { ...entry, ai_status: now.ai_status }, note: same ? item.note : 'newer' }
      }))
      if (done.length > 0) void markSeen()
      setAiFailures(0)
      if (!latest.current.some(waiting)) void look()
    } catch {
      setAiFailures((n) => n + 1)
    } finally {
      polling.current = false
    }
  }, [diaryId, look, markSeen, update])
  usePolling(pollAi, AI_STATUS_POLL_MS, beingWritten && aiFailures < MAX_POLL_FAILURES)

  if (authLoading || (userId && !about && looking)) return <div className="loading">Loading…</div>
  if (!userId) return null

  const left = items.some(waiting)

  return (
    <>
      <AppHeader back={{ href: `/diaries/${diaryId}`, label: '← Diary' }} />
      <main className="container" style={{ paddingTop: '1.5rem', maxWidth: 720 }}>
        <h1 className="page-title" style={{ marginBottom: '1rem' }}>Drafts to review</h1>
        {about?.plan.read_only && (
          <div className="error-message" style={{ marginBottom: '1rem' }}>
            <p style={{ margin: 0 }}>{readOnlyBanner(about.plan.plan_name)}</p>
            <Link href="/plans" className="plan-upgrade">Upgrade now</Link>
          </div>
        )}
        {about && items.map((item) => (
          <DraftCard
            key={item.entry.id}
            item={item}
            audience={audienceLine(about.audience, item.entry.guests ?? [])}
            unit={about.temperature_unit}
            plan={about.plan}
            aiStalled={aiFailures >= MAX_POLL_FAILURES}
            resting={resting}
            onChange={change}
          />
        ))}
        {error && <p className="error-message" role="alert" style={{ marginBottom: '1rem' }}>{error}</p>}
        {error ? (
          <button type="button" className="btn btn-secondary" onClick={() => look(left && cursor ? cursor : undefined)} disabled={looking}>
            Try again
          </button>
        ) : left && cursor ? (
          <button type="button" className="btn btn-secondary" onClick={() => look(cursor)} disabled={looking}>
            {looking ? 'Loading…' : 'Show more drafts'}
          </button>
        ) : looking ? (
          <p className="empty-state">Looking for more…</p>
        ) : !left ? (
          <div className="empty-state" role="status">
            <p>All caught up. No drafts are waiting.</p>
            <Link href={`/diaries/${diaryId}`} className="btn btn-secondary" style={{ marginTop: '1rem' }}>Back to the diary</Link>
          </div>
        ) : null}
      </main>
    </>
  )
}

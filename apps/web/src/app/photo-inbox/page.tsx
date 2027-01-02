'use client'

import { Suspense, useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import { AddedToDraft } from '@/components/AddedToDraft'
import GuestPhotoCard from '@/components/GuestPhotoCard'
import SentPhotoCard, { type DiaryChoice } from '@/components/SentPhotoCard'
import { api, type PhotoInbox } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { useFeedSummary } from '@/lib/feed-summary'
import { partyErrorMessage } from '@/lib/partyErrors'
import { readOnlyBanner } from '@/lib/plan'
import { onShowPhotoInbox } from '@/lib/talk'
import { usePolling } from '@/lib/usePolling'

/** The home server makes each picture on request, so a full inbox isn't asked for at once. */
const PAGE = 30

const LOAD_ERROR_COPY = {
  forbidden: "You can't review photos on this diary.",
  not_found: "This diary isn't available any more.",
}

/** "2 of 3 photos; the sender removed 1." from the link page's ?got=&of=, else null. */
function partialNote(got: string | null, of: string | null): string | null {
  const g = Number(got)
  const o = Number(of)
  if (!Number.isInteger(g) || !Number.isInteger(o) || g <= 0 || o <= g) return null
  return `${g} of ${o} photos; the sender removed ${o - g}.`
}

function Inbox({ only }: { only?: string }) {
  const { user, loading: authLoading } = useAuth()
  const { refresh } = useFeedSummary()
  const router = useRouter()
  const search = useSearchParams()
  const [inbox, setInbox] = useState<PhotoInbox | null>(null)
  // Added or deleted here: an answer asked for before that must not bring one back.
  const [gone, setGone] = useState<ReadonlySet<string>>(new Set())
  const [shown, setShown] = useState(PAGE)
  // Where a photo another parent sent can go; null until known.
  const [diaries, setDiaries] = useState<DiaryChoice[] | null>(null)
  const [error, setError] = useState('')
  // The entry a photo was just added to: it may share itself now (row 169).
  const [addedTo, setAddedTo] = useState<string | null>(null)

  const signedIn = !!user
  useEffect(() => {
    if (authLoading || signedIn) return
    const here = only ? `/photo-inbox?diary=${encodeURIComponent(only)}` : '/photo-inbox'
    router.replace(`/login?next=${encodeURIComponent(here)}`)
  }, [signedIn, authLoading, only, router])

  const load = useCallback(async () => {
    try {
      setInbox(await api.photoInbox.list(only))
      setError('')
    } catch (e: unknown) {
      setError(partyErrorMessage(e, 'Failed to load the photos.', LOAD_ERROR_COPY))
    }
  }, [only])

  useEffect(() => {
    if (!signedIn) return
    void Promise.resolve().then(load)
    api.diaries.list()
      .then((all) => setDiaries(all.filter((d) => d.role !== 'viewer').map(({ id, name }) => ({ id, name }))))
      .catch(() => setDiaries([]))
  }, [signedIn, load])

  useEffect(() => onShowPhotoInbox(() => void load()), [load])

  const photos = (inbox?.photos ?? []).filter((p) => !gone.has(p.id))
  const processing = inbox?.processing ?? 0
  // Photos are prepared in the background: look again until none is still being made.
  const copying = photos.some((p) => p.kind === 'sent' && p.status === 'processing')
  usePolling(load, copying ? 3000 : 10_000, signedIn && (copying || processing > 0))

  // The header's count follows what is here.
  const ready = inbox ? photos.filter((p) => p.kind === 'guest' || p.status === 'ready').length : null
  useEffect(() => {
    if (ready !== null) void refresh()
  }, [ready, refresh])

  if (authLoading || (signedIn && !inbox && !error)) return <div className="loading">Loading…</div>
  if (!user) return null

  const diaryById = new Map((inbox?.diaries ?? []).map((d) => [d.id, d]))
  const onGone = (id: string) => setGone((cur) => new Set(cur).add(id))
  const note = partialNote(search.get('got'), search.get('of'))
  const onlyName = only ? diaryById.get(only)?.name : undefined

  return (
    <>
      <AppHeader />
      <div className="container" style={{ paddingTop: '1.5rem' }}>
        <h1 className="page-title">Photo inbox</h1>
        {note && <p>{note}</p>}
        {error && <p className="error-message" role="alert">{error}</p>}
        {only && (
          <p>
            {onlyName && `Only photos for ${onlyName}. `}
            <Link href="/photo-inbox">Show all photos</Link>
          </p>
        )}
        {[...diaryById.values()].filter((d) => d.read_only).map((d) => (
          <div key={d.id} className="error-message" style={{ marginBottom: '1rem' }}>
            <p style={{ margin: 0 }}>{`${d.name}: ${readOnlyBanner(d.plan_name)}`}</p>
            <Link href="/plans" className="plan-upgrade">Upgrade now</Link>
          </div>
        ))}
        {addedTo && <AddedToDraft key={addedTo} entryId={addedTo} onDone={() => setAddedTo(null)} />}
        {inbox && photos.length === 0 && (
          <p>{only ? 'No photos are waiting.' : 'No photos are waiting. Photos from guests and other parents show up here.'}</p>
        )}
        {processing > 0 && <p>{`${processing} more ${processing === 1 ? 'is' : 'are'} getting ready.`}</p>}
        {photos.slice(0, shown).map((p) => p.kind === 'guest' ? (
          <GuestPhotoCard key={p.id} photo={p} diary={diaryById.get(p.diary_id)} onGone={onGone} onAdded={setAddedTo} />
        ) : (
          <SentPhotoCard key={p.id} photo={p} diaries={diaries} onGone={onGone} onAdded={setAddedTo} />
        ))}
        {photos.length > shown && (
          <button type="button" className="btn btn-secondary" onClick={() => setShown((n) => n + PAGE)}>
            Show more
          </button>
        )}
      </div>
    </>
  )
}

/** A diary's banner opens the inbox on that diary: each view starts afresh. */
function InboxView() {
  const only = useSearchParams().get('diary') ?? undefined
  return <Inbox key={only ?? 'all'} only={only} />
}

/**
 * The one photo inbox (row 126): photos guests sent to the diaries this person owns or
 * edits, and photos other parents sent them, waiting to be added to a diary or deleted.
 */
export default function PhotoInboxPage() {
  return (
    <Suspense fallback={<div className="loading">Loading…</div>}>
      <InboxView />
    </Suspense>
  )
}

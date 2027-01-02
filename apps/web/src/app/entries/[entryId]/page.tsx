'use client'

import { Suspense, useCallback, useEffect, useEffectEvent, useRef, useState, type CSSProperties, type RefObject } from 'react'
import AppHeader from '@/components/AppHeader'
import { EntryTalk } from '@/components/EntryTalk'
import { PeoplePictures } from '@/components/PersonAvatar'
import { useParams, useRouter, useSearchParams } from 'next/navigation'
import { api, ApiError, type Audience, type Entry, type OwnerPlan, type Person, type TemperatureUnit } from '@/lib/api'
import { formatEventTime } from '@/lib/eventTime'
import { PhotoThumbnail } from '@/components/PhotoThumbnail'
import { PhotoLightbox } from '@/components/PhotoLightbox'
import { AddPhotos } from '@/components/AddPhotos'
import { EntryAudience } from '@/components/EntryAudience'
import SendPhotos from '@/components/SendPhotos'
import { AlwaysAddCard } from '@/components/AlwaysAddCard'
import { useAuth } from '@/lib/auth-context'
import { StatusPanel } from '@/components/StatusPanel'
import { usePolling } from '@/lib/usePolling'
import { tagProblem } from '@/lib/tags'
import { listNames, onShowEntry } from '@/lib/talk'
import { useLatest } from '@/lib/useLatest'
import { useOnReturn } from '@/lib/useOnReturn'
import { formatDateRange } from '@/lib/date'
import { isMonth, monthName } from '@/lib/month'
import { WeatherBadge } from '@/components/WeatherBadge'
import { SelfShareLine } from '@/components/SelfShareLine'
import { StatusBadge } from '@/components/StatusBadge'
import { WordsToCheck } from '@/components/WordsToCheck'
import { SuggestionBox } from '@/components/SuggestionBox'
import { EntryPlace } from '@/components/EntryPlace'
import { EntryTags } from '@/components/EntryTags'
import { WhoCanSee } from '@/components/WhoCanSee'
import { MentionBox } from '@/components/MentionBox'
import { EmojiField } from '@/components/EmojiField'
import { NamedText } from '@/components/NamedText'
import { GooglePhotosPick } from '@/components/GooglePhotosPick'
import { PhotoImportNotice } from '@/components/PhotoImportNotice'
import { googleStatusMessage } from '@/lib/googleStatus'
import PlanBadge from '@/components/PlanBadge'
import LimitNote from '@/components/LimitNote'
import { aiEntryNote, aiLimitNote, formatResetDate, limitMessage, readOnlyBanner } from '@/lib/plan'
import { EVENT_REMOVED_NOTE, showEventRemovedNote } from '@/lib/entryNotes'
import { AI_BUTTON_LABELS, NEEDS_MORE_INPUT, aiButtonState, aiRefusalMessage } from '@/lib/aiButton'

const MAX_POLL_FAILURES = 5
const AI_STATUS_POLL_MS = 3000

const AI_NOTICES = {
  writing: 'AI is writing this entry. Wait a moment for the draft, or edit anyway.',
  queued: 'AI will write this entry shortly. Wait for the draft, or edit anyway.',
} as const
// For someone who cannot edit the entry: there is no Edit to fall back on.
const AI_NOTICES_NO_EDIT = {
  writing: 'AI is writing this entry.',
  queued: 'AI will write this entry shortly.',
} as const
// Polling gave up, so the status may be stale.
const AI_NOTICE_STALLED = "Couldn't check on the AI draft. Refresh the page to see it."
// The AI notice and the mid-edit warning share one callout: an accent border and body-size text.
const AI_CALLOUT_STYLE: CSSProperties = {
  display: 'flex', alignItems: 'center', gap: '0.6rem', marginBottom: '1rem',
  padding: '0.75rem 1rem', fontSize: '0.95rem',
  border: '1px solid var(--accent)', borderLeftWidth: 4, borderRadius: 6,
}

function planDetails(plan: OwnerPlan & { ai_drafts_limit: number }) {
  return [
    {
      label: 'AI drafts',
      text: `${plan.ai_drafts_left ?? 0} of ${plan.ai_drafts_limit} left · resets ${formatResetDate(plan.resets_on)}`,
    },
    {
      label: 'Photos per entry',
      text: plan.photos_per_entry == null ? 'Unlimited' : String(plan.photos_per_entry),
    },
  ]
}

/** This entry's place on the page that shows the diary's waiting drafts. */
function reviewHref(entry: Entry): string {
  return `/diaries/${entry.diary_id}/review#draft-${entry.id}`
}

/** Back to the month this was opened from in the month view, else to the diary. */
function backToDiary(diaryId: string, month: string | null): { href: string; label: string } {
  if (isMonth(month)) return { href: `/diaries/${diaryId}/calendar?month=${month}`, label: `← ${monthName(month)}` }
  return { href: `/diaries/${diaryId}`, label: '← Diary' }
}

export default function EntryDetailPage() {
  return (
    <Suspense fallback={<div className="loading">Loading…</div>}>
      <EntryDetailPageInner />
    </Suspense>
  )
}

function EntryDetailPageInner() {
  const { entryId } = useParams<{ entryId: string }>()
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()
  const searchParams = useSearchParams()
  const fromPick = searchParams.get('fromPick') === '1'
  // Opened from the page that shows the waiting drafts: go back there, to the same draft.
  const fromReview = searchParams.get('from') === 'review'

  const [entry, setEntry] = useState<Entry | null>(null)
  // Only GET /entries/{id} carries the plan; action responses have plan: null.
  // Keep the last real one so an action never blanks the badge or re-enables a grayed control.
  // Same for the owner's temperature unit: action responses carry temperature_unit: null,
  // so keep the last real one rather than falling back to °F. Taken in the render that
  // sees a new entry (row 61: state, not a ref written during render).
  const [plan, setPlan] = useState<OwnerPlan | null>(null)
  const [unit, setUnit] = useState<TemperatureUnit>('F')
  // Row 148. Like the plan, only that GET says who is tagged.
  const [tags, setTags] = useState<Person[]>([])
  const [sends, setSends] = useState(0) // photos sent, or a link turned off, on this page
  const [seenEntry, setSeenEntry] = useState<Entry | null>(null)
  if (entry !== seenEntry) {
    setSeenEntry(entry)
    if (entry?.plan) setPlan(entry.plan)
    if (entry?.temperature_unit) setUnit(entry.temperature_unit)
    if (entry?.tags) setTags(entry.tags)
  }
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [editing, setEditing] = useState(false)
  const [editTitle, setEditTitle] = useState('')
  const [editBody, setEditBody] = useState('')
  const [saving, setSaving] = useState(false)
  // Picked with @ in this edit: tagged when it is saved.
  const [picked, setPicked] = useState<Person[]>([])

  const [editEntryDate, setEditEntryDate] = useState('')
  const [editEntryEndDate, setEditEntryEndDate] = useState('')
  const [editDateError, setEditDateError] = useState('')

  const [publishing, setPublishing] = useState(false)
  const [justUs, setJustUs] = useState(false)
  const [pollingRegen, setPollingRegen] = useState(false)
  const [regenStartedAt, setRegenStartedAt] = useState<string | null>(null)
  const [regenStartedGenAt, setRegenStartedGenAt] = useState<string | null>(null)
  const [regenStartTime, setRegenStartTime] = useState<string | null>(null)
  const [regenResult, setRegenResult] = useState<'success' | 'failed' | null>(null)
  const [regenSlow, setRegenSlow] = useState(false)
  const [regenErrorMessage, setRegenErrorMessage] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [aiFailures, setAiFailures] = useState(0)
  const aiInFlightRef = useRef(false)
  // What the entry held when Edit was clicked, and the latest server copy seen mid-edit.
  const [editBase, setEditBase] = useState<{ title: string; body: string } | null>(null)
  const [serverEntry, setServerEntry] = useState<Entry | null>(null)
  const editingRef = useLatest(editing)
  const [answeringSuggestion, setAnsweringSuggestion] = useState(false)

  const [noticeKey, setNoticeKey] = useState(0)
  // A Google Photos pick was just started in a new tab: watch for the import it creates.
  const [pickerOpening, setPickerOpening] = useState(false)
  const [importInFlight, setImportInFlight] = useState(false)
  const [importCopying, setImportCopying] = useState(false)
  const googleMsg = googleStatusMessage({
    status: searchParams.get('google'),
    missing: searchParams.get('missing'),
    reason: searchParams.get('reason'),
    expected: searchParams.get('expected'),
    page: 'entry',
  })

  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null)
  const [removingIds, setRemovingIds] = useState<Set<string>>(new Set())

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [user, authLoading, router])

  useEffect(() => {
    if (!user || !entryId) return
    api.entries.get(entryId)
      .then((e) => {
        setEntry(e)
        setEditTitle(e.title ?? '')
        setEditBody(e.body_markdown ?? '')
        setEditEntryDate(e.entry_date)
        setEditEntryEndDate(e.entry_end_date ?? '')
        // Edit was already pressed there. Not while the AI writes: its text would land mid-edit.
        if (fromReview && e.can_edit && e.status === 'draft' && !e.ai_status && !e.plan?.read_only) {
          setEditBase({ title: e.title ?? '', body: e.body_markdown ?? '' })
          setEditing(true)
        }
        // If we arrived from the picker, auto-start polling for LLM body
        if (fromPick && !e.body_markdown) {
          setRegenStartedAt(e.updated_at)
          setRegenStartTime(new Date().toISOString())
          setPollingRegen(true)
        }
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [user, entryId, fromPick, fromReview])

  // Back on this page: the entry may be gone, or not for this person any more. What someone
  // is typing stays; the API refuses it if they may no longer save.
  useOnReturn(() => {
    if (!entry || editing) return
    api.entries.get(entry.id)
      .then((e) => {
        const who = (people: Person[]) => people.map((p) => p.id).join()
        if (e.status !== entry.status || e.can_edit !== entry.can_edit || who(e.tags ?? []) !== who(tags) || JSON.stringify(e.self_share ?? null) !== JSON.stringify(entry.self_share ?? null)) setEntry(e)
      })
      .catch((e: unknown) => {
        if (!(e instanceof ApiError) || e.status !== 404) return
        setEntry(null)
        setError('Entry not found.')
      })
  })

  // On screen now: the diary's owner may see roughly when a person last looked. If this
  // fails, only that is out of date.
  const openedDiaryId = entry?.diary_id // empty for a tagged friend: they aren't in it
  useEffect(() => {
    if (openedDiaryId) api.diaries.looked(openedDiaryId).catch(() => {})
  }, [openedDiaryId])

  function startEdit() {
    if (!entry) return
    setEditTitle(entry.title ?? '')
    setEditBody(entry.body_markdown ?? '')
    setEditEntryDate(entry.entry_date)
    setEditEntryEndDate(entry.entry_end_date ?? '')
    setEditDateError('')
    setPicked([])
    setEditBase({ title: entry.title ?? '', body: entry.body_markdown ?? '' })
    setServerEntry(null)
    setEditing(true)
  }

  function handleCancelEdit() {
    // Show whatever the AI wrote while the form was open.
    if (serverEntry) setEntry(serverEntry)
    setServerEntry(null)
    setEditing(false)
  }

  const aiLandedMidEdit =
    editing && !!serverEntry && !serverEntry.ai_status && !!editBase &&
    ((serverEntry.body_markdown ?? '') !== editBase.body || (serverEntry.title ?? '') !== editBase.title)

  async function handleSave() {
    if (!entry) return

    setEditDateError('')

    if (!editEntryDate) {
      setEditDateError('Start date is required')
      return
    }
    if (editEntryEndDate && editEntryEndDate < editEntryDate) {
      setEditDateError('End date must be on or after start date')
      return
    }

    setSaving(true)
    try {
      const updated = await api.entries.patch(entry.id, {
        title: editTitle || null,
        body_markdown: editBody || null,
        entry_date: editEntryDate,
        entry_end_date: editEntryEndDate || null,
        ...(picked.length > 0 ? { add_tags: picked.map((p) => p.id) } : {}),
      })
      setEntry(updated)
      setEditing(false)
      if (picked.length > 0) refreshAfterImport() // who is tagged now
      if (fromReview) router.push(reviewHref(updated))
    } catch (e: unknown) {
      const aboutTags = picked.length > 0 ? tagProblem(e) : null
      setError(limitMessage(e, plan) ?? aboutTags ?? (e instanceof Error ? e.message : 'Save failed'))
    } finally {
      setSaving(false)
    }
  }

  async function handlePublish() {
    if (!entry) return
    setPublishing(true)
    try {
      // Only what is on screen: a draft the other parent changed meanwhile, or tagged somebody
      // in, isn't published unseen.
      setEntry(await api.entries.publish(entry.id, justUs ? 'us' : 'everyone', entry.review_version))
      setError('')
      if (tags.length > 0) refreshAfterImport()
    } catch (e: unknown) {
      if (e instanceof ApiError && e.code === 'draft_changed') {
        setError('This draft changed while it was open, so it wasn’t published. This is how it is now.')
        refreshAfterImport()
        return
      }
      setError(limitMessage(e, plan) ?? (e instanceof Error ? e.message : 'Publish failed'))
    } finally {
      setPublishing(false)
    }
  }

  async function handleAudience(audience: Audience) {
    if (!entry) return
    setPublishing(true)
    try {
      setEntry(await api.entries.setAudience(entry.id, audience))
      setError('')
    } catch (e: unknown) {
      setError(limitMessage(e, plan) ?? 'That was not changed. Try again.')
    } finally {
      setPublishing(false)
    }
  }

  async function handleUnpublish() {
    if (!entry) return
    setPublishing(true)
    try {
      const updated = await api.entries.unpublish(entry.id)
      setEntry(updated)
    } catch (e: unknown) {
      if (e instanceof ApiError && e.message === 'just_us') {
        // The other parent did this while the page was open.
        setError('This entry is “Just for us” now, so it can’t go back to a draft.')
        refreshAfterImport()
        return
      }
      setError(limitMessage(e, plan) ?? (e instanceof Error ? e.message : 'Unpublish failed'))
    } finally {
      setPublishing(false)
    }
  }

  async function handleRegenerate() {
    if (!entry) return
    try {
      const regenStartedGenAt = entry.last_generation?.created_at ?? null
      setRegenStartedAt(entry.updated_at)
      setRegenStartedGenAt(regenStartedGenAt)
      setRegenStartTime(new Date().toISOString())
      setRegenResult(null)
      setRegenSlow(false)
      setRegenErrorMessage(null)
      const queued = await api.entries.regenerate(entry.id)
      // The response says whether the draft is queued; the timeout below reads it.
      setEntry((current) => (current ? { ...current, ai_status: queued.ai_status ?? null } : current))
      setPollingRegen(true)
      setError('')
    } catch (e: unknown) {
      setError(limitMessage(e, plan) ?? aiRefusalMessage(e) ?? (e instanceof Error ? e.message : 'Regenerate failed'))
    }
  }

  const pollRegen = useCallback(async () => {
    if (!entry) return
    try {
      const updated = await api.entries.get(entry.id)
      // Prefer terminating on last_generation.created_at change. Without a
      // generation record, wait for text: the draft job works out the entry's
      // place first (item 24), which changes updated_at before any draft exists.
      const genChanged = updated.last_generation != null
        ? updated.last_generation.created_at !== regenStartedGenAt
        : updated.updated_at !== regenStartedAt && !!updated.body_markdown

      if (genChanged) {
        setEntry(updated)
        setPollingRegen(false)
        setRegenSlow(false)

        if (updated.last_generation != null) {
          if (updated.last_generation.status === 'success') {
            setRegenResult('success')
            setRegenErrorMessage(null)
          } else {
            setRegenResult(null)
            setRegenErrorMessage(updated.last_generation.error ?? 'Generation failed')
          }
        } else {
          // No last_generation: fall back to old success behavior
          setRegenResult('success')
        }
      } else {
        // Keep the AI status fresh, so the timeout knows whether a draft is still coming.
        setEntry((current) =>
          current && current.ai_status !== updated.ai_status
            ? { ...current, ai_status: updated.ai_status ?? null }
            : current,
        )
      }
    } catch {
    }
  }, [entry, regenStartedAt, regenStartedGenAt])

  usePolling(pollRegen, 2000, pollingRegen)

  // A queued or running AI draft: poll until it finishes.
  const aiPending = !!entry?.ai_status && !pollingRegen
  const pollAi = useCallback(async () => {
    if (!entry || aiInFlightRef.current) return
    aiInFlightRef.current = true
    try {
      const updated = await api.entries.get(entry.id)
      // Mid-edit, take only the AI fields so nothing typed is touched.
      if (editingRef.current) setServerEntry(updated)
      setEntry((current) =>
        editingRef.current && current
          ? { ...current, ai_status: updated.ai_status, suggestion: updated.suggestion, last_generation: updated.last_generation }
          : updated,
      )
      setAiFailures(0)
    } catch {
      setAiFailures((n) => n + 1)
    } finally {
      aiInFlightRef.current = false
    }
  }, [entry, editingRef])

  usePolling(pollAi, AI_STATUS_POLL_MS, aiPending && aiFailures < MAX_POLL_FAILURES)

  const regenTimedOut = useEffectEvent(() => {
    setPollingRegen(false)
    setRegenSlow(false)
    if (entry?.ai_status) {
      // Still queued or being written: end the panel and let the AI notice
      // and its polling show the draft when it lands.
      setRegenResult(null)
      setRegenStartTime(null)
    } else {
      setRegenResult('failed')
    }
  })

  useEffect(() => {
    if (!pollingRegen) return
    const slowTimer = setTimeout(() => setRegenSlow(true), 9 * 1000)
    const failTimer = setTimeout(regenTimedOut, 60 * 1000)
    return () => {
      clearTimeout(slowTimer)
      clearTimeout(failTimer)
    }
  }, [pollingRegen])

  useEffect(() => {
    if (regenResult !== 'success') return
    const timer = setTimeout(() => {
      setRegenResult(null)
      setRegenStartTime(null)
    }, 8000)
    return () => clearTimeout(timer)
  }, [regenResult])

  async function answerSuggestion(answer: 'accept' | 'dismiss') {
    if (!entry) return
    setAnsweringSuggestion(true)
    try {
      const updated = answer === 'accept'
        ? await api.entries.acceptSuggestion(entry.id)
        : await api.entries.dismissSuggestion(entry.id)
      setEntry(updated)
      setRegenResult(null)
      setRegenStartTime(null)
    } catch (e: unknown) {
      setError(limitMessage(e, plan) ?? (e instanceof Error ? e.message : 'Could not update the suggestion'))
    } finally {
      setAnsweringSuggestion(false)
    }
  }

  const refreshAfterImport = useCallback(() => {
    api.entries.get(entryId).then(setEntry).catch(() => {})
  }, [entryId])

  // Row 169: only GET says whether a draft shares itself. After any change, ask again.
  const unsure = entry?.can_edit && entry.status === 'draft' && entry.self_share === null ? entry.review_version : undefined
  useEffect(() => {
    if (unsure === undefined) return
    let timer: ReturnType<typeof setTimeout> | undefined
    let left = false
    const ask = () =>
      api.entries.get(entryId).then(
        ({ self_share }) => {
          if (self_share && !left) setEntry((cur) => (cur?.status === 'draft' ? { ...cur, self_share } : cur))
        },
        (e: unknown) => {
          // Until it is known, the page would say "draft" of one that is about to go out.
          if (!left && !(e instanceof ApiError && e.status < 500)) timer = setTimeout(ask, 5_000)
        },
      )
    void ask()
    return () => {
      left = true
      clearTimeout(timer)
    }
  }, [unsure, entryId])

  // Tapped in the bell, about the entry that is open. What someone is typing stays.
  const showLatest = useEffectEvent(() => { if (!editing) refreshAfterImport() })
  useEffect(() => onShowEntry(entryId, () => showLatest()), [entryId])
  const askFriends = useCallback(() => api.entries.taggable(entryId), [entryId])

  function handleTags(next: Person[]) {
    if (entry?.tagged && !next.some((p) => p.id === user?.id)) {
      router.push('/feed') // they took their own tag off, and the entry closed
      return
    }
    setTags(next)
    if (entry?.can_edit) refreshAfterImport() // Publish says which version was read, tags too
  }

  async function handleDelete() {
    if (!entry) return
    if (!confirm('Delete this entry? You can restore it for 30 days, then it’s erased for good.')) return
    setDeleting(true)
    try {
      await api.entries.delete(entry.id)
      router.push(fromReview ? `/diaries/${entry.diary_id}/review` : backToDiary(entry.diary_id, searchParams.get('month')).href)
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Delete failed')
      setDeleting(false)
    }
  }

  if (authLoading || loading) return <div className="loading">Loading…</div>
  if (!user) return null
  if (!entry) return <div className="container" style={{ paddingTop: '1.5rem' }}><p className="error-message">{error || 'Entry not found.'}</p></div>

  const readOnly = plan?.read_only ?? false
  const aiStalled = aiFailures >= MAX_POLL_FAILURES
  const aiOut = plan?.ai_drafts_left === 0
  const aiButton = aiButtonState(entry)
  const photoRoom = plan == null || plan.photos_per_entry == null
    ? null
    : Math.max(0, plan.photos_per_entry - entry.photos.length)

  return (
    <>
      <AppHeader
        back={
          entry.tagged ? { href: '/feed', label: '← Feed' }
            : fromReview ? { href: reviewHref(entry), label: '← Drafts to review' }
              : backToDiary(entry.diary_id, searchParams.get('month'))
        }
      />

      <div className="container" style={{ paddingTop: '1.5rem', maxWidth: 720 }}>
        {error && <p className="error-message" style={{ marginBottom: '1rem' }}>{error}</p>}
        {googleMsg && (
          <p className={googleMsg.isError ? 'error-message' : 'success-message'} style={{ marginBottom: '1rem' }}>
            {googleMsg.text}
          </p>
        )}

        {readOnly && plan && <p className="error-message" style={{ marginBottom: '1rem' }}>{readOnlyBanner(plan.plan_name)}</p>}
        {plan && plan.ai_drafts_limit != null && (
          <div style={{ marginBottom: '0.75rem' }}>
            <PlanBadge
              label="AI drafts"
              used={plan.ai_drafts_limit - (plan.ai_drafts_left ?? 0)}
              limit={plan.ai_drafts_limit}
              resetsOn={plan.resets_on}
              details={planDetails(plan as OwnerPlan & { ai_drafts_limit: number })}
            />
          </div>
        )}

        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', marginBottom: '0.25rem', flexWrap: 'wrap' }}>
          {entry.can_edit && <StatusBadge entry={entry} />}
          <span style={{ fontSize: '0.875rem', color: 'var(--text-muted)' }}>{formatDateRange(entry.entry_date, entry.entry_end_date)}{entry.child_age && ` · ${entry.child_age}`}</span>
          <WeatherBadge enrichments={entry.enrichments ?? []} unit={unit} />
        </div>
        {entry.can_edit && !editing && (
          <SelfShareLine entry={entry} onKept={(self_share) => setEntry({ ...entry, self_share })} onGone={refreshAfterImport} />
        )}
        {!editing && <EntryPlace entry={entry} onUpdated={setEntry} readOnly={readOnly} />}
        {/* Hidden while editing, not removed: photos may still be on their way. */}
        {entry.can_edit && (
          <div hidden={editing}>
            <AddPhotos
              entry={entry}
              onChanged={setEntry}
              room={readOnly ? 0 : photoRoom}
              googlePhotos={<GooglePhotosPick entry={entry} inFlight={importInFlight} copying={importCopying} disabled={readOnly || photoRoom === 0} onStarted={() => setNoticeKey((k) => k + 1)} onOpeningChange={setPickerOpening} />}
            />
          </div>
        )}

        {/* Hidden while editing, not removed, so it doesn't ask again. */}
        {fromPick && entry.can_edit && (
          <div hidden={editing}>
            <AlwaysAddCard entryId={entryId} diaryId={entry.diary_id} aiDraftsLimit={plan?.ai_drafts_limit ?? null} />
          </div>
        )}

        {editing ? (
          <div className="card" style={{ marginTop: '1rem' }}>
            <div className="form-field">
              <label className="form-label" htmlFor="entry-date">Start date</label>
              <input
                id="entry-date"
                type="date"
                value={editEntryDate}
                onChange={(e) => setEditEntryDate(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label className="form-label" htmlFor="entry-end-date">End date (optional)</label>
              <input
                id="entry-end-date"
                type="date"
                value={editEntryEndDate}
                onChange={(e) => setEditEntryEndDate(e.target.value)}
              />
            </div>
            <EmojiField id="entry-title" name="Title" value={editTitle} onChange={setEditTitle} button="Add an emoji to the title">
              {(box: RefObject<HTMLInputElement | null>) => (
                <input
                  ref={box}
                  id="entry-title"
                  type="text"
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  placeholder="(no title)"
                />
              )}
            </EmojiField>
            <EmojiField id="entry-body" name="Body" value={editBody} onChange={setEditBody} button="Add an emoji to the text">
              {(box: RefObject<HTMLTextAreaElement | null>) => (
                <MentionBox
                  boxRef={box}
                  id="entry-body"
                  label="Tag a friend"
                  people={askFriends}
                  value={editBody}
                  onChange={setEditBody}
                  onPick={(p) => setPicked((all) => (all.some((x) => x.id === p.id) || tags.some((x) => x.id === p.id) ? all : [...all, p]))}
                  rows={20}
                  style={{ width: '100%', fontFamily: 'inherit', fontSize: '0.9rem', resize: 'vertical' }}
                  placeholder="Entry body (Markdown)"
                />
              )}
            </EmojiField>
            {picked.length > 0 && (
              <div className="entry-tags" style={{ marginBottom: '0.75rem' }}>
                <p role="status">{listNames(picked.map((p) => p.name))} will be tagged when you save.</p>
                <div className="friend-picks">
                  {picked.map((p) => (
                    <button key={p.id} type="button" className="btn btn-secondary" onClick={() => setPicked((all) => all.filter((x) => x.id !== p.id))}>
                      Don’t tag {p.name}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {editDateError && (
              <p className="error-message" style={{ marginBottom: '0.5rem' }}>{editDateError}</p>
            )}
            {aiLandedMidEdit && (
              <p role="status" style={AI_CALLOUT_STYLE}>
                The AI draft arrived while you were editing. Save to keep your text instead, or Cancel to read the AI draft.
              </p>
            )}
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button className="btn btn-primary" onClick={handleSave} disabled={saving || !editEntryDate}>
                {saving ? 'Saving…' : 'Save'}
              </button>
              <button className="btn btn-secondary" onClick={handleCancelEdit} disabled={saving}>
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <>
            <h1 style={{ fontSize: '1.75rem', fontWeight: 700, margin: '0.5rem 0 1rem', overflowWrap: 'anywhere' }}>
              {entry.title ?? <span style={{ color: 'var(--text-muted)', fontStyle: 'italic' }}>(no title yet)</span>}
            </h1>
            {entry.tagged && entry.owner && <p className="entry-tags-line">From {entry.owner.name}</p>}
            <EntryTags
              entryId={entry.id}
              tags={tags}
              status={entry.status}
              canEdit={entry.can_edit}
              readOnly={readOnly}
              userId={user.id}
              outside={entry.tagged}
              onChange={handleTags}
            />
            {entry.can_edit && (
              <WhoCanSee
                entryId={entry.id}
                diaryId={entry.diary_id}
                status={entry.status}
                tags={tags}
                sends={sends}
                disabled={publishing || readOnly}
                onTags={handleTags}
                onAudience={handleAudience}
              />
            )}

            {entry.can_edit && entry.rule_matches && entry.rule_matches.length > 0 && (
              <div style={{ marginBottom: '0.75rem', fontSize: '0.85rem', color: 'var(--text-muted)', overflowWrap: 'anywhere' }}>
                Captured by rule{entry.rule_matches.length !== 1 ? 's' : ''}:{' '}
                {entry.rule_matches.map((m, i) => (
                  <span key={m.rule_id}>
                    {i > 0 && ', '}
                    <a href={`/rules/${m.rule_id}`} style={{ color: 'var(--accent)', textDecoration: 'none' }}>
                      {m.rule_name}
                    </a>
                  </span>
                ))}
              </div>
            )}

            {entry.can_edit && entry.body_source === 'fallback' && (
              <p style={{ fontStyle: 'italic', color: 'var(--text-muted)', marginBottom: '1rem', fontSize: '0.85rem' }}>
                Generated from calendar events — LLM draft was not available. Edit or regenerate.
              </p>
            )}

            {showEventRemovedNote(entry) && <LimitNote>{EVENT_REMOVED_NOTE}</LimitNote>}

            {entry.status === 'draft' && <WordsToCheck words={entry.flagged_tokens} />}

            {entry.last_generation?.error === 'ai_draft_limit' && aiOut && plan && (
              <LimitNote>{aiEntryNote(plan.resets_on)}</LimitNote>
            )}

            {regenErrorMessage && (
              <div
                className="bg-red-50 border border-red-200 text-red-800 rounded p-3 text-sm flex items-start gap-2"
                style={{ marginBottom: '1rem' }}
              >
                <span style={{ flex: 1 }}>
                  {regenErrorMessage === 'ai_draft_limit' && plan
                    ? aiLimitNote(plan.resets_on)
                    : `AI generation failed: ${regenErrorMessage}. Your text was not changed.`}
                </span>
                <button
                  onClick={() => setRegenErrorMessage(null)}
                  style={{ background: 'none', border: 'none', cursor: 'pointer', color: 'inherit', padding: 0, lineHeight: 1, flexShrink: 0 }}
                  aria-label="Dismiss"
                >
                  ×
                </button>
              </div>
            )}

            {entry.ai_status && !pollingRegen && (
              <div role="status" data-testid="ai-notice" style={AI_CALLOUT_STYLE}>
                {aiStalled ? null : entry.ai_status === 'writing' ? (
                  <span className="spinner" aria-hidden="true" style={{ width: 16, height: 16 }} />
                ) : (
                  <span aria-hidden="true">⏱</span>
                )}
                <span>
                  {aiStalled
                    ? AI_NOTICE_STALLED
                    : (entry.can_edit && !readOnly ? AI_NOTICES : AI_NOTICES_NO_EDIT)[entry.ai_status]}
                </span>
              </div>
            )}

            {entry.body_markdown ? (
              <div
                className="card"
                data-testid="entry-body"
                style={{ whiteSpace: 'pre-wrap', lineHeight: 1.7, fontSize: '0.95rem', overflowWrap: 'anywhere' }}
              >
                <NamedText text={entry.body_markdown} names={tags.map((p) => p.name)} />
              </div>
            ) : (
              <div className="empty-state">
                <p>{entry.can_edit ? 'No content yet. Trigger a scan or regenerate to generate a draft.' : 'Nothing written for this day yet.'}</p>
              </div>
            )}

            {entry.suggestion && (
              <SuggestionBox
                suggestion={entry.suggestion}
                busy={answeringSuggestion}
                readOnly={readOnly}
                onAccept={() => answerSuggestion('accept')}
                onDismiss={() => answerSuggestion('dismiss')}
              />
            )}

          </>
        )}

        {/* Stays mounted in Edit mode so polling and the photo refresh keep working; just not shown. */}
        {entry.can_edit && (
          <div hidden={editing}>
            <PhotoImportNotice
              entryId={entry.id}
              refreshKey={noticeKey}
              watching={pickerOpening}
              onFinished={refreshAfterImport}
              onInFlightChange={(inFlight, copying) => {
                setImportInFlight(inFlight)
                setImportCopying(copying)
              }}
            />
          </div>
        )}

        {!editing && (
          <>
            {/* Photo strip */}
            {entry.photos && entry.photos.length > 0 && (
              <section>
                <h3>Photos</h3>
                <ul className="photo-grid">
                  {entry.photos.map((p, i) => (
                    <li key={p.id}>
                      <PhotoThumbnail
                        photoId={p.id}
                        alt=""
                        onClick={() => setLightboxIndex(i)}
                        className="thumbnail"
                      />
                      {entry.can_edit && <button
                        type="button"
                        className="thumbnail-action"
                        aria-label="Remove photo from entry"
                        disabled={removingIds.has(p.id) || readOnly}
                        onClick={async (e) => {
                          e.stopPropagation();
                          if (removingIds.has(p.id)) return;
                          setRemovingIds(prev => new Set(prev).add(p.id))
                          try {
                            await api.photos.detachFromEntry(entry.id, p.id)
                            const refreshed = await api.entries.get(entry.id)
                            setEntry(refreshed)
                          } catch (err: unknown) {
                            setError(limitMessage(err, plan) ?? (err instanceof Error ? err.message : 'Failed to remove photo'))
                          } finally {
                            setRemovingIds(prev => { const next = new Set(prev); next.delete(p.id); return next; })
                          }
                        }}
                      >
                        ×
                      </button>}
                    </li>
                  ))}
                </ul>
                {/* A private entry sends nothing out of the family. */}
                {entry.can_edit && entry.status !== 'just_us' && (
                  <SendPhotos
                    entryId={entry.id}
                    photoIds={entry.photos.map((p) => p.id)}
                    readOnly={readOnly}
                    plan={plan}
                    onChanged={() => setSends((n) => n + 1)}
                  />
                )}
              </section>
            )}

            {lightboxIndex !== null && entry.photos && (
              <PhotoLightbox
                photoIds={entry.photos.map(p => p.id)}
                index={lightboxIndex}
                onIndexChange={setLightboxIndex}
                onClose={() => setLightboxIndex(null)}
                day={entry.entry_date}
              />
            )}

            {/* What people say, in its own section: never part of the entry (row 122). */}
            {entry.status !== 'draft' && (
              <section id="comments" className="entry-talk">
                <PeoplePictures>
                  <EntryTalk key={entry.id} entryId={entry.id} justUs={entry.status === 'just_us'} tagged={tags.map((p) => p.id).join(' ')} alwaysOpen />
                </PeoplePictures>
              </section>
            )}

            {/* Owner and editors only: viewers read the entry, not what it was made from (Andrew, 2026-11-23). */}
            {entry.can_edit && entry.events && entry.events.length > 0 && (
              <details open style={{ marginTop: '1.5rem' }}>
                <summary style={{ cursor: 'pointer', fontWeight: '600', fontSize: '0.9rem', color: 'var(--text-muted)', marginBottom: '0.5rem' }}>
                  Source events ({entry.events.length})
                </summary>
                <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
                  {entry.events.map((event) => (
                    <li key={event.id} style={{ padding: '0.4rem 0', borderTop: '1px solid var(--border)', overflowWrap: 'anywhere' }}>
                      <div style={{ fontWeight: '500' }}>
                        {formatEventTime(event, entry.tz_override ?? undefined)} — {event.summary || '(no title)'}
                      </div>
                      {event.location && (
                        <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>{event.location}</div>
                      )}
                      {event.attendees && event.attendees.length > 0 && (
                        <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                          {event.attendees.length} attendee{event.attendees.length !== 1 ? 's' : ''}
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              </details>
            )}

            {(pollingRegen || regenResult !== null) && (
              <StatusPanel
                state={pollingRegen ? 'running' : regenResult!}
                headline={
                  pollingRegen
                    ? (regenSlow
                        ? 'Still working — this is taking longer than expected…'
                        : (entry.body_markdown ? 'Regenerating draft…' : 'Generating draft…'))
                    : regenResult === 'success'
                      ? (entry.suggestion ? 'Suggestion ready below your text' : 'Draft generated')
                      : 'Generation is taking longer than expected — refresh the page to check'
                }
                startedAt={regenStartTime ?? undefined}
                onDismiss={() => { setRegenResult(null); setRegenStartTime(null) }}
              />
            )}
            {entry.can_edit && <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1.25rem', flexWrap: 'wrap' }}>
              <button className="btn btn-secondary" onClick={startEdit} disabled={readOnly}>
                Edit
              </button>
              {entry.status === 'draft' ? (
                <button className="btn btn-primary" onClick={handlePublish} disabled={publishing || readOnly}>
                  {publishing ? 'Publishing…' : justUs ? 'Publish just for us' : 'Publish'}
                </button>
              ) : entry.status === 'published' && (
                <button className="btn btn-secondary" onClick={handleUnpublish} disabled={publishing || readOnly}>
                  {publishing ? 'Unpublishing…' : 'Unpublish'}
                </button>
              )}
              <button
                className="btn btn-secondary"
                onClick={handleRegenerate}
                disabled={pollingRegen || readOnly || aiOut || aiButton.needsMoreInput}
                aria-describedby={aiOut && plan ? 'ai-limit-note' : undefined}
                title={aiButton.needsMoreInput ? NEEDS_MORE_INPUT : undefined}
              >
                {AI_BUTTON_LABELS[aiButton.mode][pollingRegen ? 'running' : 'idle']}
              </button>
              <button className="btn btn-danger" onClick={handleDelete} disabled={deleting}>
                {deleting ? 'Deleting…' : 'Delete'}
              </button>
            </div>}
            {entry.can_edit && entry.status === 'draft' && (
              <EntryAudience justUs={justUs} onJustUs={setJustUs} disabled={publishing || readOnly} />
            )}
            {aiOut && plan && <LimitNote id="ai-limit-note">{aiLimitNote(plan.resets_on)}</LimitNote>}
          </>
        )}
      </div>
    </>
  )
}

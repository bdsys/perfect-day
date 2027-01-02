'use client'

import { useEffect, useId, useRef, useState } from 'react'
import Link from 'next/link'
import { AiStatusBadge } from '@/components/AiStatusBadge'
import { NamedText } from '@/components/NamedText'
import { PlaceLine } from '@/components/EntryPlace'
import LimitNote from '@/components/LimitNote'
import { PhotoLightbox } from '@/components/PhotoLightbox'
import { PhotoThumbnail } from '@/components/PhotoThumbnail'
import { SelfShareLine } from '@/components/SelfShareLine'
import { TOO_LATE } from '@/lib/selfShare'
import { SuggestionBox } from '@/components/SuggestionBox'
import { WeatherBadge } from '@/components/WeatherBadge'
import { WordsToCheck } from '@/components/WordsToCheck'
import { api, ApiError, type Entry, type OwnerPlan, type TemperatureUnit } from '@/lib/api'
import { formatDateRange } from '@/lib/date'
import { EVENT_REMOVED_NOTE, showEventRemovedNote } from '@/lib/entryNotes'
import { limitMessage } from '@/lib/plan'

export interface ReviewItem {
  /** What the card shows. Never replaced under someone reading it without saying so. */
  entry: Entry
  state: 'waiting' | 'published' | 'trashed' | 'gone'
  /** changed: this is a newer version than the one they had. newer: there is one they aren't shown yet. */
  note: 'changed' | 'newer' | null
}

export const hasStory = (entry: Entry) => !!entry.body_markdown?.trim()

const TALL = { minHeight: 44 }

/** All of a draft's photos at once, so a wrong one is noticed. Each is fetched when it comes near the screen (PhotoThumbnail). */
function DraftPhotos({ photoIds, day }: { photoIds: string[]; day: string }) {
  const [open, setOpen] = useState<number | null>(null)
  return (
    <>
      <ul className="photo-grid" style={{ margin: '0 0 1rem' }}>
        {photoIds.map((id, i) => (
          <li key={id}>
            <button
              type="button"
              aria-label={`Photo ${i + 1} of ${photoIds.length}`}
              onClick={() => setOpen(i)}
              style={{ display: 'block', width: '100%', padding: 0, border: 0, background: 'none' }}
            >
              <PhotoThumbnail photoId={id} alt="" className="thumbnail" />
            </button>
          </li>
        ))}
      </ul>
      {open !== null && (
        <PhotoLightbox photoIds={photoIds} index={open} onIndexChange={setOpen} onClose={() => setOpen(null)} day={day} />
      )}
    </>
  )
}

interface Props {
  item: ReviewItem
  /** "Ana and Ben will see this." */
  audience: string
  unit: TemperatureUnit
  plan: OwnerPlan
  /** The page gave up asking about the AI, so its status may be old. */
  aiStalled: boolean
  /** Another card was just dealt with and this one moved: a second tap isn't meant for it. */
  resting: boolean
  onChange: (id: string, change: Partial<ReviewItem>) => void
}

/** One waiting draft in full, with what to do about it; one line once that is done. */
export function DraftCard({ item, audience, unit, plan, aiStalled, resting, onChange }: Props) {
  const { entry, state, note } = item
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const titleId = useId()
  const root = useRef<HTMLElement>(null)
  // A button that did its work is gone, and the page is shorter: stay with this draft.
  const acted = useRef(false)
  useEffect(() => {
    if (!acted.current) return
    acted.current = false
    root.current?.focus({ preventScroll: true })
    root.current?.scrollIntoView({ block: 'start' })
  }, [item])

  function settle(change: Partial<ReviewItem>) {
    acted.current = true
    onChange(entry.id, change)
  }

  async function act(work: () => Promise<void>, fallback: string) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await work()
    } catch (e: unknown) {
      if (e instanceof ApiError && e.status === 404) settle({ state: 'gone', note: null })
      else setError(limitMessage(e, plan) ?? fallback)
    } finally {
      setBusy(false)
    }
  }

  async function showLatest(why: ReviewItem['note']) {
    const latest = await api.entries.get(entry.id)
    const published = latest.status !== 'draft'
    settle({ entry: latest, state: published ? 'published' : 'waiting', note: published ? null : why })
  }

  const publish = () =>
    act(async () => {
      try {
        settle({ entry: await api.entries.publish(entry.id, 'everyone', entry.review_version), state: 'published', note: null })
      } catch (e: unknown) {
        if (!(e instanceof ApiError && e.code === 'draft_changed')) throw e
        await showLatest('changed')
      }
    }, 'Could not publish it. Try again.')

  const discard = () =>
    act(async () => {
      try {
        await api.entries.discardDraft(entry.id)
        settle({ state: 'trashed', note: null })
      } catch (e: unknown) {
        if (!(e instanceof ApiError && e.code === 'not_a_draft')) throw e
        await showLatest(null)
      }
    }, 'Could not remove it. Try again.')

  // Only the GET says who outside the diary is tagged (row 148). Without it, the version that was
  // on screen stays, so Publish asks whether anything changed.
  const reread = (saved: Entry) =>
    api.entries.get(saved.id).catch(() => ({ ...saved, guests: entry.guests, self_share: entry.self_share, review_version: entry.review_version }))

  const undo = () =>
    act(async () => {
      const back = await reread(await api.entries.restore(entry.id))
      settle({ entry: back, state: back.status !== 'draft' ? 'published' : 'waiting', note: null })
    }, 'Could not bring it back. Try again.')

  const answerSuggestion = (answer: 'acceptSuggestion' | 'dismissSuggestion') =>
    act(
      async () => settle({ entry: await reread(await api.entries[answer](entry.id)), note: null }),
      'Could not update the suggestion. Try again.',
    )

  const day = formatDateRange(entry.entry_date, entry.entry_end_date)
  const title = entry.title?.trim() || '(no title yet)'
  const anchor = { id: `draft-${entry.id}`, tabIndex: -1, style: { scrollMarginTop: '4.5rem', marginBottom: '1rem', outline: 'none' } }
  const failed = error && <p className="error-message" role="alert" style={{ margin: '0.5rem 0 0' }}>{error}</p>

  if (state !== 'waiting') {
    return (
      <section ref={root} {...anchor} className="card" aria-label={`${title}, ${day}`}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap', overflowWrap: 'anywhere' }}>
          <span style={{ flex: '1 1 12rem' }}>
            {state === 'published' && <>Published: <strong>{title}</strong></>}
            {state === 'trashed' && <>Moved to Deleted entries: <strong>{title}</strong></>}
            {state === 'gone' && <>This draft is no longer here: <strong>{title}</strong></>}
          </span>
          {state === 'published' && (
            <Link href={`/entries/${entry.id}?from=review`} className="btn btn-secondary" style={TALL}>View</Link>
          )}
          {state === 'trashed' && (
            <button type="button" className="btn btn-secondary" style={TALL} onClick={undo} disabled={busy}>Undo</button>
          )}
        </div>
        {failed}
      </section>
    )
  }

  const readOnly = plan.read_only
  const story = hasStory(entry)
  const photoIds = entry.photos.map((p) => p.id)
  // Nothing to read yet, and the AI is on it.
  const beingWritten = !story && !!entry.ai_status
  const off = busy || resting || readOnly

  return (
    <article ref={root} {...anchor} className="card" aria-labelledby={titleId}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.25rem 0.75rem', flexWrap: 'wrap', fontSize: '0.875rem', color: 'var(--text-muted)' }}>
        <span>{day}</span>
        <WeatherBadge enrichments={entry.enrichments ?? []} unit={unit} />
        <PlaceLine entry={entry} />
        <AiStatusBadge status={entry.ai_status} stalled={aiStalled} />
      </div>
      <h2 id={titleId} style={{ fontSize: '1.35rem', margin: '0.35rem 0 0.75rem', overflowWrap: 'anywhere' }}>{title}</h2>

      <SelfShareLine
        entry={entry}
        onKept={(self_share) => onChange(entry.id, { entry: { ...entry, self_share } })}
        onGone={(late) => void act(() => showLatest(null), 'Could not load it. Try again.').then(() => { if (late) setError(TOO_LATE) })}
      />

      {note === 'changed' && (
        <p role="status" className="success-message" style={{ marginBottom: '1rem' }}>
          This draft changed while you were reading, so it wasn&apos;t published. This is the new version.
        </p>
      )}

      {photoIds.length > 0 && <DraftPhotos photoIds={photoIds} day={entry.entry_date} />}

      {story ? (
        <div data-testid="draft-story" style={{ whiteSpace: 'pre-wrap', lineHeight: 1.7, fontSize: '0.95rem', overflowWrap: 'anywhere', marginBottom: '1rem' }}>
          <NamedText text={entry.body_markdown ?? ''} names={(entry.tags ?? []).map((p) => p.name)} />
        </div>
      ) : (
        <p style={{ color: 'var(--text-muted)', marginBottom: '1rem' }}>
          {beingWritten ? 'It will show up here when it’s ready.' : 'Nothing written for this day yet.'}
        </p>
      )}

      {entry.suggestion && (
        <div style={{ marginBottom: '1rem' }}>
          <SuggestionBox
            suggestion={entry.suggestion}
            busy={busy || resting}
            readOnly={readOnly}
            onAccept={() => answerSuggestion('acceptSuggestion')}
            onDismiss={() => answerSuggestion('dismissSuggestion')}
          />
        </div>
      )}

      {note === 'newer' && (
        <div role="status" className="success-message" style={{ marginBottom: '1rem', display: 'flex', gap: '0.75rem', alignItems: 'center', flexWrap: 'wrap' }}>
          <span>There is a newer version of this draft.</span>
          <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => act(() => showLatest(null), 'Could not load it. Try again.')}>
            Show it
          </button>
        </div>
      )}

      {showEventRemovedNote(entry) && !beingWritten && <LimitNote>{EVENT_REMOVED_NOTE}</LimitNote>}
      <WordsToCheck words={entry.flagged_tokens} />

      {!beingWritten && <p style={{ fontSize: '0.85rem', color: 'var(--text-muted)', marginBottom: '0.5rem', overflowWrap: 'anywhere' }}>{audience}</p>}
      <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
        {(story || photoIds.length > 0) && (
          <button type="button" className="btn btn-primary" style={TALL} aria-describedby={titleId} onClick={publish} disabled={off}>
            {busy ? 'Working…' : 'Publish'}
          </button>
        )}
        <Link
          href={`/entries/${entry.id}?from=review`}
          className="btn btn-secondary"
          style={TALL}
          aria-describedby={titleId}
          // So the browser's own Back finds this draft again too.
          onClick={() => window.history.replaceState(window.history.state, '', `#draft-${entry.id}`)}
        >
          Edit
        </Link>
        {!beingWritten && (
          <button type="button" className="btn btn-secondary" style={TALL} aria-describedby={titleId} onClick={discard} disabled={off}>
            Not this one
          </button>
        )}
      </div>
      {failed}
    </article>
  )
}

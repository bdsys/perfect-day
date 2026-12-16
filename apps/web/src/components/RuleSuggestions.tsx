'use client'

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { api, ApiError, type Rule, type RuleCondition, type RuleSuggestion } from '@/lib/api'
import { formatShortDate } from '@/lib/date'
import { limitMessage } from '@/lib/plan'

type AddState = 'adding' | 'added' | { error: string }

/**
 * "Generate rules with AI": nothing goes to the AI until the tap, and nothing is saved
 * without Add. The suggestions live only in the pop-up.
 */
export function RuleSuggestions({
  diaryId,
  readOnlyReason,
  aiDraftsLimit,
  onAdded,
}: {
  diaryId: string
  /** Why the diary can't be changed; null: it can. */
  readOnlyReason: string | null
  /** The owner's AI drafts a month; null: no limit. */
  aiDraftsLimit: number | null
  onAdded: (rule: Rule) => void
}) {
  // Null until known, and when loading it fails.
  const [ready, setReady] = useState<boolean | null>(null)
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState('')
  const [nothingLeft, setNothingLeft] = useState(false)
  const [shown, setShown] = useState<RuleSuggestion[] | null>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const noteId = useId()

  useEffect(() => {
    let gone = false
    api.rules.suggestionsReady(diaryId)
      .then((r) => { if (!gone) setReady(r.ready) })
      .catch(() => {}) // an extra: the rules page works without it
    return () => { gone = true }
  }, [diaryId])

  async function ask() {
    if (asking) return
    setAsking(true)
    setError('')
    setNothingLeft(false)
    try {
      const { suggestions } = await api.rules.suggest(diaryId)
      if (suggestions.length > 0) setShown(suggestions)
      else setNothingLeft(true)
    } catch (e: unknown) {
      const code = e instanceof ApiError ? e.code : undefined
      if (code === 'not_enough_entries') setReady(false)
      else if (code === 'suggestion_limit') setError("You've used today's 5 tries. Try again tomorrow.")
      // Row 112: the agreement screen normally comes first; this covers an older tab.
      else if (code === 'ai_agreement_required') setError('Agree to the AI first: reload the page.')
      else setError(limitMessage(e) ?? "Couldn't get suggestions. Try again.")
    } finally {
      setAsking(false)
    }
  }

  const close = useCallback(() => {
    setShown(null)
    buttonRef.current?.focus()
  }, [])

  if (ready === null) return null

  const off = readOnlyReason !== null || !ready
  const note = readOnlyReason ?? (ready
    ? 'Sends the titles and places of events behind your published entries to the AI.'
    : 'Publish at least 3 entries made from calendar events to use this.')

  return (
    <div style={{ marginBottom: '1.5rem' }}>
      <button
        ref={buttonRef}
        className="btn btn-secondary"
        aria-describedby={noteId}
        disabled={off}
        // Not `disabled` while waiting: that would drop the keyboard's place.
        aria-disabled={asking || undefined}
        onClick={ask}
      >
        {asking ? 'Thinking…' : 'Generate rules with AI'}
      </button>
      <p id={noteId} style={{ margin: '0.4rem 0 0', fontSize: '0.85rem', color: 'var(--text-muted)' }}>{note}</p>
      {/* Always here, so a screen reader reads its text when it appears. */}
      <p role="status" style={{ margin: nothingLeft ? '0.4rem 0 0' : 0 }}>
        {nothingLeft && 'No new rules to suggest right now.'}
      </p>
      {error && <p role="alert" className="error-message" style={{ margin: '0.4rem 0 0' }}>{error}</p>}
      {shown && (
        <SuggestionsDialog
          diaryId={diaryId}
          suggestions={shown}
          aiDraftsLimit={aiDraftsLimit}
          onAdded={onAdded}
          onFailedAfterClose={setError}
          onClose={close}
        />
      )}
    </div>
  )
}

function SuggestionsDialog({
  diaryId,
  suggestions,
  aiDraftsLimit,
  onAdded,
  onFailedAfterClose,
  onClose,
}: {
  diaryId: string
  suggestions: RuleSuggestion[]
  aiDraftsLimit: number | null
  onAdded: (rule: Rule) => void
  /** A save failed when the pop-up, where it would say so, was already closed. */
  onFailedAfterClose: (message: string) => void
  onClose: () => void
}) {
  const [states, setStates] = useState<Record<string, AddState>>({})
  const [skipped, setSkipped] = useState<string[]>([])
  const dialogRef = useRef<HTMLDivElement>(null)
  const closedRef = useRef(false)
  const headingId = useId()
  const left = suggestions.filter((s) => !skipped.includes(s.name))

  useEffect(() => {
    closedRef.current = false
    dialogRef.current?.focus()
    return () => { closedRef.current = true }
  }, [])

  async function add(s: RuleSuggestion) {
    if (states[s.name] === 'adding') return
    setStates((prev) => ({ ...prev, [s.name]: 'adding' }))
    try {
      const rule = await api.rules.create(diaryId, { name: s.name, condition: s.condition, source: 'ai' })
      setStates((prev) => ({ ...prev, [s.name]: 'added' }))
      // The buttons go away, so the keyboard would otherwise lose its place.
      dialogRef.current?.focus()
      onAdded(rule)
    } catch (e: unknown) {
      if (closedRef.current) {
        onFailedAfterClose(`Couldn't add "${s.name}". ${limitMessage(e) ?? ''}`.trim())
        return
      }
      const message = limitMessage(e) ?? "Couldn't add it. Try again."
      setStates((prev) => ({ ...prev, [s.name]: { error: message } }))
    }
  }

  function skip(s: RuleSuggestion) {
    if (left.length === 1) {
      onClose()
      return
    }
    setSkipped((prev) => [...prev, s.name])
    dialogRef.current?.focus()
  }

  // On the window: the keyboard must not be lost when the focus is not in the pop-up.
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        onClose()
        return
      }
      if (e.key !== 'Tab') return
      const buttons = dialogRef.current?.querySelectorAll<HTMLElement>('button:not([disabled])')
      if (!buttons || buttons.length === 0) return
      const first = buttons[0]
      const last = buttons[buttons.length - 1]
      const at = document.activeElement
      const outside = !dialogRef.current?.contains(at)
      if (e.shiftKey && (outside || at === first || at === dialogRef.current)) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && (outside || at === last)) {
        e.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  return (
    // No closing on a tap outside: it would lose the list, and a try with it.
    <div
      // Keeps the focus in the pop-up.
      onMouseDown={(e) => { if (e.target === e.currentTarget) e.preventDefault() }}
      style={{
        position: 'fixed', inset: 0, zIndex: 100, background: 'var(--backdrop)',
        display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '1rem',
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={headingId}
        tabIndex={-1}
        className="card"
        style={{ width: '100%', maxWidth: 560, maxHeight: '100%', overflowY: 'auto', outline: 'none', overflowWrap: 'anywhere' }}
      >
        <h2 id={headingId} style={{ margin: '0 0 0.5rem', fontSize: '1.15rem' }}>Suggested rules</h2>
        <p style={{ margin: '0 0 0.25rem', color: 'var(--text-muted)', fontSize: '0.9rem' }}>Added rules work from now on.</p>
        {aiDraftsLimit !== null && (
          <p style={{ margin: '0 0 0.25rem', color: 'var(--text-muted)', fontSize: '0.9rem' }}>
            {`Each new entry uses 1 of your ${aiDraftsLimit} AI drafts a month.`}
          </p>
        )}
        <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
          {left.map((s) => (
            <SuggestionItem key={s.name} suggestion={s} state={states[s.name]} onAdd={() => add(s)} onSkip={() => skip(s)} />
          ))}
        </ul>
        <div style={{ borderTop: '1px solid var(--border)', paddingTop: '0.75rem' }}>
          <button className="btn btn-secondary" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  )
}

function SuggestionItem({
  suggestion: s,
  state,
  onAdd,
  onSkip,
}: {
  suggestion: RuleSuggestion
  state: AddState | undefined
  onAdd: () => void
  onSkip: () => void
}) {
  const nameId = useId()
  const events = `${s.matched_count} event${s.matched_count === 1 ? '' : 's'}`
  const withPlace = isAboutPlaces(s.condition)

  return (
    <li aria-labelledby={nameId} style={{ borderTop: '1px solid var(--border)', padding: '0.75rem 0' }}>
      <p id={nameId} style={{ margin: 0, fontWeight: 600 }}>{s.name}</p>
      <p style={{ margin: '0.25rem 0 0', fontSize: '0.9rem' }}>{`Would have matched ${events} in the last 90 days.`}</p>
      {s.examples.map((e, i) => (
        <p key={i} style={{ margin: '0.15rem 0 0', fontSize: '0.85rem', color: 'var(--text-muted)' }}>
          {e.date ? `${formatShortDate(`${e.date}T00:00:00`)}: ` : ''}
          {e.summary || '(No title)'}
          {withPlace && e.location ? `, ${e.location}` : ''}
        </p>
      ))}
      {state !== 'added' && (
        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', marginTop: '0.5rem' }}>
          <button className="btn btn-primary" aria-label={`Add ${s.name}`} aria-disabled={state === 'adding' || undefined} onClick={onAdd}>Add</button>
          <button className="btn btn-secondary" aria-label={`Skip ${s.name}`} disabled={state === 'adding'} onClick={onSkip}>Skip</button>
        </div>
      )}
      {typeof state === 'object' && (
        <p role="alert" className="error-message" style={{ margin: '0.5rem 0 0' }}>{state.error}</p>
      )}
      {/* Always here, so a screen reader reads its text when it appears. */}
      <p role="status" style={{ margin: state === 'added' ? '0.5rem 0 0' : 0 }}>{state === 'added' && 'Added'}</p>
    </li>
  )
}

function isAboutPlaces(condition: RuleCondition): boolean {
  return 'children' in condition ? condition.children.some(isAboutPlaces) : condition.field === 'location'
}

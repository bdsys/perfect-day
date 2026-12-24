'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { api, ApiError, type CalendarChoice, type CalendarChoices } from '@/lib/api'
import { limitMessage } from '@/lib/plan'

const muted = { fontSize: '0.85rem', color: 'var(--text-muted)' }

const PROBLEMS: Record<NonNullable<CalendarChoice['problem']>, string> = {
  gone: "Google can't find this calendar any more, or it is no longer shared with you. Untick it to stop seeing this.",
  failed: "We couldn't read this calendar last time. We'll keep trying.",
}

function saveError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 'calendar_unknown') return 'Google no longer lists one of these calendars. Reload the page and choose again.'
    if (e.code === 'calendar_not_connected') return 'Google Calendar is disconnected. Reconnect it on the diary’s page.'
    const limit = limitMessage(e, undefined)
    if (limit) return limit
  }
  return "Couldn't save your calendars. Try again."
}

/** Which of the owner's Google calendars the diary reads (row 76). Nothing is read until it is saved. */
export default function CalendarsCard({ diaryId, scanEnabled }: { diaryId: string; scanEnabled: boolean }) {
  const [data, setData] = useState<CalendarChoices | null>(null)
  const [ticked, setTicked] = useState<Set<string>>(new Set())
  const [failed, setFailed] = useState(false)
  const [hidden, setHidden] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)

  const show = useCallback((choices: CalendarChoices) => {
    setData(choices)
    setTicked(new Set(choices.calendars.filter((c) => c.selected).map((c) => c.id)))
  }, [])

  const load = useCallback(() => {
    return api.diaries.getCalendars(diaryId)
      .then(show)
      .catch((e: unknown) => {
        // Only the owner chooses: for anyone else there is nothing to show.
        if (e instanceof ApiError && e.status === 403) setHidden(true)
        else setFailed(true)
      })
  }, [diaryId, show])

  useEffect(() => { void load() }, [load])

  function toggle(id: string, on: boolean) {
    setSaved(false)
    setError('')
    setTicked((before) => {
      const next = new Set(before)
      if (on) next.add(id)
      else next.delete(id)
      return next
    })
  }

  async function save() {
    if (!data) return
    setSaving(true)
    setError('')
    setSaved(false)
    try {
      show(await api.diaries.setCalendars(diaryId, data.calendars.filter((c) => ticked.has(c.id)).map((c) => c.id)))
      setSaved(true)
    } catch (e: unknown) {
      setError(saveError(e))
    } finally {
      setSaving(false)
    }
  }

  if (hidden) return null

  const changed = !!data && data.calendars.some((c) => c.selected !== ticked.has(c.id))
  const problem = !data || !changed ? ''
    : ticked.size === 0 ? 'Choose at least one calendar. To stop reading all of them, turn off Auto-scan above.'
    : ticked.size > data.max ? `A diary can read up to ${data.max} calendars.`
    : ''
  const unticked = data ? data.calendars.filter((c) => c.selected && !ticked.has(c.id)).length : 0

  return (
    <section className="card" style={{ marginBottom: '1rem' }} aria-labelledby="calendars-heading">
      <h2 id="calendars-heading" style={{ fontSize: '1rem', fontWeight: 600, margin: 0 }}>Calendars</h2>
      <p style={{ ...muted, margin: '0.15rem 0 0.75rem' }}>
        This diary reads only the calendars you tick. Turning one off keeps the entries you already have.
      </p>

      {failed ? (
        <>
          <p role="alert" style={{ margin: '0 0 0.5rem' }}>Couldn&apos;t get your calendars from Google.</p>
          <button type="button" className="btn btn-secondary" onClick={() => { setFailed(false); void load() }}>Try again</button>
        </>
      ) : !data ? (
        <p style={{ ...muted, margin: 0 }}>Loading your calendars…</p>
      ) : data.calendar !== 'connected' ? (
        <p style={{ margin: 0 }}>
          {data.calendar === 'lost' ? 'Google Calendar is disconnected. ' : 'Google Calendar isn’t connected yet. '}
          <Link href={`/diaries/${diaryId}`}>{data.calendar === 'lost' ? 'Reconnect it' : 'Connect it'} on the diary&apos;s page</Link>
        </p>
      ) : (
        <>
          <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
            {data.calendars.map((c) => (
              <li key={c.id}>
                <label style={{ display: 'flex', alignItems: 'flex-start', gap: '0.6rem', padding: '0.5rem 0', cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    style={{ marginTop: '0.25rem', flexShrink: 0 }}
                    checked={ticked.has(c.id)}
                    disabled={saving}
                    onChange={(e) => toggle(c.id, e.target.checked)}
                  />
                  <span style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
                    {c.name ?? 'Main calendar'}
                    {c.main && c.name && <span style={{ ...muted, display: 'block' }}>Your main calendar</span>}
                    {c.shared && <span style={{ ...muted, display: 'block' }}>Shared with you</span>}
                    {c.problem && <span style={{ ...muted, display: 'block' }}>{PROBLEMS[c.problem]}</span>}
                  </span>
                </label>
              </li>
            ))}
          </ul>
          <div aria-live="polite">
            {unticked > 0 && !problem && (
              <p style={{ ...muted, margin: '0.5rem 0 0' }}>
                When you save, we delete the events we read from the {unticked > 1 ? 'calendars' : 'calendar'} you
                unticked, except those in your entries. Your entries stay, drafts too. If you tick{' '}
                {unticked > 1 ? 'them' : 'it'} again later, we read {unticked > 1 ? 'them' : 'it'} again.
              </p>
            )}
          </div>
          {(error || problem) && <div role="alert" className="error-message" style={{ marginTop: '0.5rem' }}>{error || problem}</div>}
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '0.75rem', marginTop: '0.75rem' }}>
            <button type="button" className="btn btn-primary" disabled={saving || !changed || !!problem} onClick={() => void save()}>
              {saving ? 'Saving…' : 'Save calendars'}
            </button>
            <span role="status" style={muted}>
              {saved && (scanEnabled ? 'Saved. New entries can take a few minutes.' : 'Saved. They will be read when Auto-scan is on.')}
            </span>
          </div>
        </>
      )}
    </section>
  )
}

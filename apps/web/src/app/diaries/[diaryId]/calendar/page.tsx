'use client'

import { Suspense, useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { useParams, useRouter, useSearchParams } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import { MonthTable } from '@/components/MonthTable'
import { api, type DiaryMonth } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { formatDate, formatDateRange } from '@/lib/date'
import { STATUS_LABELS } from '@/lib/entryAudience'
import { addMonths, covers, isMonth, monthName } from '@/lib/month'
import { useOnReturn } from '@/lib/useOnReturn'

/** A month of the diary (backlog P-7): tap a marked day to open what is on it. */
function MonthView() {
  const { diaryId } = useParams<{ diaryId: string }>()
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()
  const asked = useSearchParams().get('month')
  // null: the newest month with an entry, which the server picks.
  const [month, setMonth] = useState(isMonth(asked) ? asked : null)
  const [data, setData] = useState<DiaryMonth | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [openDay, setOpenDay] = useState<string | null>(null)
  const dayHeading = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [user, authLoading, router])

  const signedIn = !!user
  useEffect(() => {
    if (!signedIn) return
    let stale = false
    api.entries.month(diaryId, month)
      .then((d) => { if (!stale) { setData(d); setFailed(false) } })
      .catch(() => { if (!stale) setFailed(true) })
    return () => { stale = true }
  }, [signedIn, diaryId, month, attempt])

  // Back on this page: an entry may be gone, or not for this person any more.
  useOnReturn(() => {
    if (!signedIn || !data) return
    api.entries.month(diaryId, data.month).then(
      (d) => setData((cur) => (cur?.month === d.month ? d : cur)),
      () => {},
    )
  })

  // The list opens below the month, on a phone often off the screen: go there.
  useEffect(() => {
    if (openDay) dayHeading.current?.focus()
  }, [openDay])

  function go(to: string) {
    setMonth(to)
    setFailed(false)
    setOpenDay(null)
    // So Back from an entry returns here. Replaced: Back from here still leaves the page.
    window.history.replaceState(null, '', `?month=${to}`)
  }

  if (authLoading || (signedIn && !data && !failed)) return <div className="loading">Loading…</div>
  if (!user) return null

  const shown = month ?? data?.month ?? null
  // While another month loads, `data` still holds the last one.
  const entries = data && data.month === shown && !failed ? data.entries : null
  const canGoBack = !!(shown && data?.first_month && shown > data.first_month)
  const canGoOn = !!(shown && data?.last_month && shown < data.last_month)
  const months = data?.months ?? []
  const onOpenDay = entries && openDay ? entries.filter((e) => covers(e, openDay)) : []

  return (
    <>
      <AppHeader back={{ href: `/diaries/${diaryId}`, label: '← Diary' }} />
      <div className="container" style={{ paddingTop: '1.5rem' }}>
        <h1 className="page-title" style={{ marginBottom: '1rem' }}>Month view</h1>

        {shown && (
          <>
            {/* aria-disabled, not disabled: reaching the last month must not drop keyboard focus. */}
            <div className="cal-toolbar">
              <button type="button" className="btn btn-secondary month-step" aria-label="Previous month"
                aria-disabled={!canGoBack} onClick={() => canGoBack && go(addMonths(shown, -1))}>←</button>
              <h2 style={{ flex: 1, textAlign: 'center' }}>{monthName(shown)}</h2>
              <button type="button" className="btn btn-secondary month-step" aria-label="Next month"
                aria-disabled={!canGoOn} onClick={() => canGoOn && go(addMonths(shown, 1))}>→</button>
            </div>
            <MonthTable month={shown} entries={entries ?? []} openDay={openDay} listId="day-entries"
              onDay={(day) => setOpenDay((now) => (now === day ? null : day))} />
          </>
        )}

        {failed ? (
          <div className="error-message" role="alert">
            <p>Could not load this month.</p>
            <button type="button" className="btn btn-secondary" onClick={() => { setFailed(false); setAttempt((n) => n + 1) }}>
              Try again
            </button>
          </div>
        ) : shown && (
          <p role="status" className="month-note">
            {!entries ? 'Loading…'
              : entries.length === 0 ? `No entries in ${monthName(shown)}`
              : `${entries.length} ${entries.length === 1 ? 'entry' : 'entries'} in ${monthName(shown)}`}
          </p>
        )}
        {entries?.some((e) => e.status === 'draft') && (
          <p className="month-note" aria-hidden="true">
            <span className="month-dot" /> <span>Published</span> <span className="month-dot is-draft" /> <span>Draft</span>
          </p>
        )}

        {onOpenDay.length > 0 && openDay && (
          <section id="day-entries" aria-labelledby="day-heading" style={{ marginTop: '1rem' }}>
            <h2 id="day-heading" ref={dayHeading} tabIndex={-1} className="month-day-heading">{formatDate(openDay)}</h2>
            {onOpenDay.map((e) => (
              <Link key={e.id} href={`/entries/${e.id}?month=${encodeURIComponent(shown ?? '')}`} style={{ display: 'block', textDecoration: 'none', color: 'inherit' }}>
                <div className={`entry-card ${e.status}`}>
                  {e.entry_end_date && <div className="entry-date">{formatDateRange(e.entry_date, e.entry_end_date)}</div>}
                  <div className="entry-title">{e.title || '(no title yet)'}</div>
                  {e.status === 'draft' && <span className="status-badge status-draft">draft</span>}
                  {e.status === 'just_us' && <span className="status-badge status-just_us">{STATUS_LABELS.just_us}</span>}
                </div>
              </Link>
            ))}
          </section>
        )}

        {months.length > 2 && shown && (
          <p style={{ marginTop: '1.5rem' }}>
            <label htmlFor="go-to-month" className="form-label">Go to month</label>
            <select id="go-to-month" className="month-jump" value={shown} onChange={(e) => go(e.target.value)}>
              {/* The arrows can stop on a month without a start in it; the box still has to say which. */}
              {[...new Set([...months, shown])].sort().reverse().map((m) => (
                <option key={m} value={m}>{monthName(m)}</option>
              ))}
            </select>
          </p>
        )}
      </div>
    </>
  )
}

export default function MonthViewPage() {
  return (
    <Suspense fallback={<div className="loading">Loading…</div>}>
      <MonthView />
    </Suspense>
  )
}

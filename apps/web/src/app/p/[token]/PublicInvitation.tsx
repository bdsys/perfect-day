'use client'

import { useCallback, useEffect, useState } from 'react'
import { ApiError, parseApiError } from '@/lib/api'
import type { RsvpIn } from '@/lib/api'
import { formatClockTime, formatListDate } from '@/lib/date'
import type { PublicPage, PublicPartyData } from '@/lib/publicApi'
import MyPollAnswers from '@/components/MyPollAnswers'
import RsvpForm from '@/components/RsvpForm'
import GuestPhotoUpload from '@/components/GuestPhotoUpload'
import PublicWishList from './PublicWishList'
import { directionsUrl, googleCalendarUrl } from '@/lib/invitationCalendar'
import { SITE_URL } from '@/lib/site'

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const STORAGE_KEY = 'pd-rsvps'
const GENERIC = 'Something went wrong. Please try again.'

const ERROR_COPY: Record<string, string> = {
  invalid_name: 'Please type your name (up to 60 letters).',
  invalid_rsvp: 'Please check your answer: a Yes needs at least one person.',
  party_full: 'This party has all the answers it can take.',
  rsvp_closed: 'Answers are closed for this party.',
  rsvp_not_found: 'That answer was already removed.',
  invalid_poll: 'The questions just changed. Please check your answers and save again.',
}

// The secret lives only in this browser's storage and the X-Rsvp-Secret header; never a URL the API sees.
type Secrets = Record<string, string>

function readSecrets(): Secrets {
  try {
    const v = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}')
    return v && typeof v === 'object' && !Array.isArray(v) ? v : {}
  } catch {
    return {}
  }
}

function writeSecrets(v: Secrets) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(v))
  } catch {
    // Private mode or blocked storage: the answer still works, it just isn't remembered.
  }
}

function errorCopy(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 429) return 'Too many tries. Please wait a little and try again.'
    return (e.code && ERROR_COPY[e.code]) || (e.message && ERROR_COPY[e.message]) || GENERIC
  }
  return GENERIC
}

const isCode = (e: unknown, code: string) => e instanceof ApiError && (e.code === code || e.message === code)

/** " (1 adult, 2 children)", or nothing when nobody is counted. */
function countsText(adults: number, children: number): string {
  const parts = []
  if (adults > 0 || children > 0) {
    parts.push(`${adults} ${adults === 1 ? 'adult' : 'adults'}`, `${children} ${children === 1 ? 'child' : 'children'}`)
  }
  return parts.length ? ` (${parts.join(', ')})` : ''
}

interface Mine extends RsvpIn {
  name: string
}

export default function PublicInvitation({ token, initial }: { token: string; initial: PublicPartyData }) {
  const [party, setParty] = useState(initial)
  const [secret, setSecret] = useState<string | null>(null)
  const [mine, setMine] = useState<Mine | null>(null)
  const [checking, setChecking] = useState(false)
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [justMade, setJustMade] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  // The remembered answer could not be fetched: never offer a new answer meanwhile.
  const [lookupFailed, setLookupFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  const base = `${API_BASE}/v1/public/${encodeURIComponent(token)}`

  const forget = useCallback(() => {
    const next = { ...readSecrets() }
    delete next[token]
    writeSecrets(next)
    setSecret(null)
    setMine(null)
  }, [token])

  const reloadParty = useCallback(async () => {
    try {
      const res = await fetch(base, { cache: 'no-store' })
      if (!res.ok) return
      const page: PublicPage = await res.json()
      if (page.kind === 'party') setParty(page.party)
    } catch {
      // The counts are only a nicety.
    }
  }, [base])

  // Read the hash and storage after mount so the server HTML and the first client render match.
  useEffect(() => {
    let found: string | null = null
    try {
      found = new URLSearchParams(window.location.hash.slice(1)).get('rsvp')
    } catch {
      found = null
    }
    if (found) {
      writeSecrets({ ...readSecrets(), [token]: found })
      // Take the secret out of the address bar so a screenshot or a shared tab doesn't carry it.
      window.history.replaceState(null, '', window.location.pathname)
    } else {
      found = readSecrets()[token] ?? null
    }
    if (!found) return
    const s = found
    let live = true
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setSecret(s)
    setChecking(true)
    setLookupFailed(false)
    ;(async () => {
      try {
        const res = await fetch(`${base}/rsvp`, { headers: { 'X-Rsvp-Secret': s }, cache: 'no-store' })
        if (!res.ok) throw await parseApiError(res)
        const body = await res.json()
        if (live) setMine({ ...body, food_note: body.food_note ?? '', poll: body.poll ?? [] })
      } catch (e) {
        // The parent removed it (or the link is dead): forget it and show the empty form.
        if (live && isCode(e, 'rsvp_not_found')) forget()
        else if (live) setLookupFailed(true)
      } finally {
        if (live) setChecking(false)
      }
    })()
    return () => {
      live = false
    }
  }, [token, base, forget, attempt])

  async function submit(body: RsvpIn) {
    setBusy(true)
    setError(null)
    try {
      if (secret && mine) {
        const sent = { ...body, name: mine.name }
        const res = await fetch(`${base}/rsvp`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Rsvp-Secret': secret },
          body: JSON.stringify(sent),
        })
        if (!res.ok) throw await parseApiError(res)
        setMine({ ...sent, name: mine.name })
        setEditing(false)
      } else if (secret) {
        return // Never create a second answer while one is remembered.
      } else {
        const res = await fetch(`${base}/rsvps`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        })
        if (!res.ok) throw await parseApiError(res)
        const created: { secret: string } = await res.json()
        writeSecrets({ ...readSecrets(), [token]: created.secret })
        setSecret(created.secret)
        setMine({ ...body, name: (body.name ?? '').trim() })
        setJustMade(`${window.location.origin}/p/${token}#rsvp=${created.secret}`)
      }
      await reloadParty()
    } catch (e) {
      setError(errorCopy(e))
      if (isCode(e, 'rsvp_not_found')) {
        forget()
        setEditing(false)
        setJustMade(null)
      }
      if (isCode(e, 'rsvp_closed') || isCode(e, 'party_full') || isCode(e, 'invalid_poll')) await reloadParty()
    } finally {
      setBusy(false)
    }
  }

  async function remove() {
    if (!secret) return
    setBusy(true)
    setError(null)
    try {
      const res = await fetch(`${base}/rsvp`, { method: 'DELETE', headers: { 'X-Rsvp-Secret': secret } })
      if (!res.ok) {
        const err = await parseApiError(res)
        if (isCode(err, 'rsvp_not_found')) forget()
        throw err
      }
      forget()
      setJustMade(null)
      setEditing(false)
      await reloadParty()
    } catch (e) {
      setError(errorCopy(e))
    } finally {
      setBusy(false)
    }
  }

  async function copy() {
    if (!justMade) return
    try {
      await navigator.clipboard.writeText(justMade)
      setCopied(true)
    } catch {
      // The link is on screen to copy by hand.
    }
  }

  const when = party.end_time
    ? `${formatClockTime(party.start_time)} – ${formatClockTime(party.end_time)}`
    : formatClockTime(party.start_time)
  const sharedBy = party.shared_by ?? 'the family'
  const directions = directionsUrl(party.place, party.address)
  // The link the calendar entry carries back to this page (Andrew, 2026-12-14).
  const inviteUrl = `${SITE_URL}/p/${encodeURIComponent(token)}`
  // Without a start instant (an API from before row 107) the calendar links stay hidden rather
  // than break the page.
  const calendarReady = !Number.isNaN(Date.parse(party.starts_at ?? ''))

  if (party.cancelled) {
    return (
      <main className="container" style={{ padding: '2rem 1rem', maxWidth: 640 }}>
        <h1>{party.title}</h1>
        <p>{formatListDate(party.party_date)}</p>
        <p>This party is cancelled</p>
        {mine && (
          <>
            <button type="button" className="btn btn-secondary" onClick={remove} disabled={busy}>
              Delete my answer
            </button>
            {error && <p role="alert" className="error-message">{error}</p>}
          </>
        )}
        {/* Uploads are closed, but a sender's link still shows and deletes their own photos. */}
        <GuestPhotoUpload token={token} sharedBy={party.shared_by} open={false} onlyOwn />
      </main>
    )
  }

  return (
    <main className="container" style={{ padding: '2rem 1rem', maxWidth: 640 }}>
      <h1>
        <span style={{ display: 'block' }}>You&apos;re invited</span>
        <span style={{ display: 'block' }}>{party.title}</span>
      </h1>
      <p>{formatListDate(party.party_date)}</p>
      <p>{when}</p>
      {party.place && <p>{party.place}</p>}
      {party.address && <p>{party.address}</p>}
      {/* Row 107. rel="noreferrer": the page's address holds the link's secret. */}
      <p style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem' }}>
        {directions && (
          <a className="btn btn-secondary" href={directions} target="_blank" rel="noopener noreferrer">
            Get directions
          </a>
        )}
        {calendarReady && (
          <>
            <a className="btn btn-secondary" href={`/p/${encodeURIComponent(token)}/calendar.ics`} rel="noreferrer">
              Add to calendar
            </a>
            <a
              className="btn btn-secondary"
              href={googleCalendarUrl(party, inviteUrl)}
              target="_blank"
              rel="noopener noreferrer"
            >
              Add to Google Calendar
            </a>
          </>
        )}
      </p>
      {party.note && <p>{party.note}</p>}
      {party.rsvp_by && <p>{`RSVP by ${formatListDate(party.rsvp_by)}`}</p>}
      {party.no_gifts && <p>No gifts, please</p>}
      {party.coming !== null && party.coming > 0 && <p>{`${party.coming} coming`}</p>}

      {party.wish_list && <PublicWishList token={token} initial={party.wish_list} embedded />}

      <section aria-label="RSVP">
        {checking ? null : lookupFailed ? (
          <>
            <p>We couldn&apos;t load your answer. Please try again in a minute.</p>
            <button type="button" className="btn btn-secondary" onClick={() => setAttempt((n) => n + 1)}>
              Try again
            </button>
          </>
        ) : mine ? (
          <>
            <h2>Your answer</h2>
            {justMade && (
              <div>
                <p>Keep this link to change or delete your answer:</p>
                <p>Don&apos;t share it: it opens your answer.</p>
                <p style={{ wordBreak: 'break-all' }}>{justMade}</p>
                <button type="button" className="btn btn-secondary" onClick={copy}>Copy</button>
                {copied && <span role="status"> Copied</span>}
              </div>
            )}
            {editing && party.rsvp_open ? (
              <>
                <RsvpForm initial={mine} askName={false} seenBy={party.shared_by} questions={party.questions ?? []} busy={busy} onSubmit={submit} onDelete={remove} />
                <button type="button" className="btn btn-secondary" onClick={() => setEditing(false)}>Cancel</button>
              </>
            ) : (
              <>
                <p>
                  {mine.name}: {mine.answer === 'yes' ? 'Yes' : mine.answer === 'no' ? 'No' : 'Maybe'}
                  {mine.answer !== 'no' && countsText(mine.adults, mine.children)}
                </p>
                {mine.answer !== 'no' && <MyPollAnswers questions={party.questions ?? []} poll={mine.poll ?? []} />}
                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  {party.rsvp_open && (
                    <button type="button" className="btn btn-secondary" onClick={() => setEditing(true)} disabled={busy}>
                      Change
                    </button>
                  )}
                  <button type="button" className="btn btn-secondary" onClick={remove} disabled={busy}>
                    Delete my answer
                  </button>
                </div>
              </>
            )}
          </>
        ) : party.rsvp_open ? (
          <>
            <h2>Will you come?</h2>
            <p>{`Only ${sharedBy} and the people helping with this invitation see your answer.`}</p>
            <RsvpForm initial={null} askName seenBy={party.shared_by} questions={party.questions ?? []} busy={busy} onSubmit={submit} />
          </>
        ) : (
          <p>Answers are closed for this party.</p>
        )}
        {error && <p role="alert" className="error-message">{error}</p>}
      </section>

      <GuestPhotoUpload
        token={token}
        sharedBy={party.shared_by}
        open={party.photos_open}
        closedNote="You can add photos here once the party starts."
      />
    </main>
  )
}

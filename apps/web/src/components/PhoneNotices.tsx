'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useAuth } from '@/lib/auth-context'
import { deviceWord, pushStatus, pushSupport, turnOff, turnOn, type PushState, type PushStatus } from '@/lib/push'

const DISMISSED = 'phone-notices-dismissed'
const FAILED = 'That didn’t work. Try again.'

function wasDismissed(): boolean {
  try {
    return localStorage.getItem(DISMISSED) === '1'
  } catch {
    return false
  }
}

/** Phone notices in this browser. `state` is null until known, or when the server can't say. */
function usePhoneNotices(ask: boolean) {
  const userId = useAuth().user?.id
  const [status, setStatus] = useState<PushStatus | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!ask || !userId) return
    let live = true
    pushStatus().then(
      (s) => live && setStatus(s),
      () => {},
    )
    return () => {
      live = false
    }
  }, [ask, userId])

  async function change(work: () => Promise<PushState>) {
    setBusy(true)
    setError('')
    try {
      const state = await work()
      setStatus((s) => s && { ...s, state })
    } catch {
      setError(FAILED)
    } finally {
      setBusy(false)
    }
  }

  return {
    state: status?.state ?? null,
    busy,
    error,
    on: () => change(() => turnOn(userId!, status!.publicKey)),
    off: () => change(() => turnOff().then(() => 'off' as const)),
  }
}

/** Web notices on an iPhone or iPad work only from the Home Screen. */
function HomeScreenSteps() {
  return (
    <ol>
      <li>Tap Share, the square with an arrow pointing up. If you don’t see it, tap ••• first.</li>
      <li>Tap Add to Home Screen, then Add.</li>
      <li>Open Perfect Day from your Home Screen, and sign in if it asks.</li>
      <li>Tap Turn on there.</li>
    </ol>
  )
}

const WHAT_IT_SAYS = 'It only says who it’s from, like “A new entry from Dad”.'
const HowItGetsToYou = () => <Link href="/ai">How it gets to you</Link>

/** On the Feed, until it is turned on or waved away in this browser. */
export function PhoneNoticesInvite() {
  const [hidden, setHidden] = useState(wasDismissed)
  const { state, busy, error, on } = usePhoneNotices(!hidden && pushSupport() !== 'unsupported')
  const [asked, setAsked] = useState(false)
  if (hidden || (state !== 'off' && state !== 'home-screen' && !(asked && state))) return null

  function dismiss() {
    try {
      localStorage.setItem(DISMISSED, '1')
    } catch {}
    setHidden(true)
  }

  return (
    <section className="card feed-empty phone-notices" aria-labelledby="phone-notices-h">
      <h2 id="phone-notices-h">{`Get a notice on this ${deviceWord()} when there’s a new entry`}</h2>
      {state === 'on' ? (
        <p role="status">It’s on. You can turn it off in Profile, under Notices.</p>
      ) : state === 'blocked' ? (
        <p role="status">Your browser is set to block notices from Perfect Day. You can allow them in its settings.</p>
      ) : (
        <p>{WHAT_IT_SAYS} <HowItGetsToYou /></p>
      )}
      {state === 'home-screen' && <HomeScreenSteps />}
      <div className="phone-notices-buttons">
        {state === 'off' && (
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => {
              setAsked(true)
              void on()
            }}
          >
            Turn on
          </button>
        )}
        <button type="button" className="btn btn-secondary" onClick={state === 'on' ? () => setHidden(true) : dismiss}>
          {state === 'off' || state === 'home-screen' ? 'Not now' : 'OK'}
        </button>
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
    </section>
  )
}

/** In Profile, under Notices. */
export function PhoneNoticesSwitch() {
  const { state, busy, error, on, off } = usePhoneNotices(true)
  if (!state || state === 'hidden') return null
  const device = deviceWord()
  return (
    <div className="phone-notices">
      <label className="switch-row">
        <span>{`New entries, on this ${device}`}</span>
        <input
          type="checkbox"
          role="switch"
          className="switch"
          checked={state === 'on'}
          disabled={busy || (state !== 'on' && state !== 'off')}
          onChange={(e) => void (e.target.checked ? on() : off())}
        />
      </label>
      <div className="profile-helper">
        {state === 'unsupported' && (
          <p>{`This browser can’t show notices from Perfect Day. On a computer or an Android phone, Chrome and Firefox can.`}</p>
        )}
        {state === 'blocked' && (
          <p>This browser is set to block notices from Perfect Day. Allow them in its settings, then come back here.</p>
        )}
        {state === 'home-screen' && (
          <>
            <p>{`On an ${device === 'iPad' ? 'iPad' : 'iPhone'}, notices work once Perfect Day is on your Home Screen:`}</p>
            <HomeScreenSteps />
          </>
        )}
        {(state === 'on' || state === 'off') && (
          <p>A notice when a diary shared with you has a new entry, not at night. {WHAT_IT_SAYS} <HowItGetsToYou /></p>
        )}
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
    </div>
  )
}

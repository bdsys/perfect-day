'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { api, ApiError, type Friend, type LibraryPhoto } from '../lib/api'
import { useAuth } from '../lib/auth-context'
import { useEscape } from '../lib/useEscape'
import DisplayNameForm from './DisplayNameForm'
import { MAX_SEND } from './SendPhotos'

interface Props {
  photos: LibraryPhoto[]
  onBack: () => void
  /** What to say about it. */
  onSent: (said: string) => void
}

const count = (n: number) => `${n} photo${n === 1 ? '' : 's'}`

function saidOf({ sent, already }: { sent: number; already: number }, name: string): string {
  if (sent === 0) return `${name} already has ${already === 1 ? 'this photo' : 'these photos'}.`
  const rest = already === 0 ? '' : already === 1 ? ' They already have the other one.' : ` They already have the other ${already}.`
  return `Sent ${count(sent)} to ${name}.${rest}`
}

function problem(e: unknown, name: string): string {
  switch (e instanceof ApiError ? e.code : null) {
    case 'friend_box_full':
      return `${name} has no room for these photos right now. Nothing was sent.`
    case 'not_a_friend':
      return `You and ${name} aren’t friends any more.`
    case 'friend_has_no_name':
      return 'They haven’t filled in their name yet.'
    case 'not_found':
      return 'Some of these photos aren’t in your library any more. Nothing was sent.'
    default:
      return 'That was not sent. Try again.'
  }
}

/** Ticked library photos to a friend by name (row 156). For anybody else there is the link on
 *  an entry. */
export function SendLibraryPhotos({ photos, onBack, onSent }: Props) {
  const { refreshUser } = useAuth()
  const [friends, setFriends] = useState<Friend[] | null | 'failed'>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [needsName, setNeedsName] = useState<Friend | null>(null)

  useEscape(busy ? null : onBack)

  useEffect(() => {
    let gone = false
    api.friends.list().then(
      (all) => { if (!gone) setFriends(all.friends.filter((f) => f.has_name)) },
      () => { if (!gone) setFriends('failed') },
    )
    return () => { gone = true }
  }, [])

  async function send(to: Friend, name?: string) {
    setBusy(true)
    setError('')
    try {
      if (name) {
        await api.auth.updateProfile({ display_name: name })
        refreshUser().catch(() => undefined)
      }
      const answer = await api.photoLibrary.send(photos.map((p) => p.id), to.id)
      onSent(saidOf(answer, to.name))
    } catch (e: unknown) {
      // The friend reads who sent the photos, so the sender needs a name first.
      if (e instanceof ApiError && e.code === 'display_name_required') setNeedsName(to)
      else setError(problem(e, to.name))
    } finally {
      setBusy(false)
    }
  }

  const over = photos.length - MAX_SEND
  const justUs = photos.filter((p) => p.just_us).length
  return (
    <div role="group" aria-label="Send to a friend">
      {over > 0 ? (
        <p>{`You can send ${MAX_SEND} at a time. Untick ${over} to go on.`}</p>
      ) : friends === 'failed' ? (
        <p role="alert">Couldn’t load your friends. Go back and try again.</p>
      ) : friends?.length === 0 ? (
        <p>You have no friends here to send photos to yet. Add them under <Link href="/profile/friends">Friends and family</Link>.</p>
      ) : friends && (
        <>
          {justUs > 0 && (
            <p className="photo-just-us">
              {justUs} of these {justUs === 1 ? 'is' : 'are'} on an entry that is “Just for us”.
            </p>
          )}
          <p>A friend gets their own copy at once, without the place it was taken. It can’t be taken back.</p>
          <div className="friend-picks">
            {friends.map((f) => (
              <button key={f.id} type="button" className="btn btn-secondary" disabled={busy} onClick={() => void send(f)}>
                Send to {f.name}
              </button>
            ))}
          </div>
          {needsName && <DisplayNameForm submitLabel="Save and send" busy={busy} onSubmit={(name) => void send(needsName, name)} />}
        </>
      )}
      {error && <p role="alert" className="error-message">{error}</p>}
      <div className="photo-lib-actions">
        <button type="button" className="btn btn-secondary" disabled={busy} onClick={onBack}>
          {busy ? 'Sending…' : 'Back'}
        </button>
      </div>
    </div>
  )
}

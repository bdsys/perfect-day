'use client'

import { useEffect, useState } from 'react'
import { api, ApiError, type Friend, type Person } from '@/lib/api'
import { listNames } from '@/lib/talk'

/** The friends you can pick by name (row 147). None when they can't be loaded: the link still
 *  works for everybody. */
export function useNamedFriends(wanted = true): Friend[] {
  const [friends, setFriends] = useState<Friend[]>([])
  useEffect(() => {
    if (!wanted) return
    let gone = false
    api.friends.list().then(
      (all) => { if (!gone) setFriends(all.friends.filter((f) => f.has_name)) },
      () => {},
    )
    return () => { gone = true }
  }, [wanted])
  return friends
}

const PROBLEMS: Record<string, (noun: string) => string> = {
  not_a_friend: () => 'You aren’t friends with them any more.',
  friend_has_no_name: () => 'They haven’t filled in their name yet.',
  page_closed: (noun) => `This ${noun} can’t be opened right now, so it was not sent.`,
  display_name_required: () => 'Fill in your name in your profile first, so they know who sent it.',
}

interface Props {
  sentTo: Person[]
  noun: 'wish list' | 'invitation'
  disabled: boolean
  onSend: (friendId: string) => Promise<void>
}

/** Under a page's link: tell a friend about it, without sending the link yourself. */
export function SendToFriends({ sentTo, noun, disabled, onSend }: Props) {
  const friends = useNamedFriends()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const picks = friends.filter((f) => !sentTo.some((p) => p.id === f.id))

  async function send(id: string) {
    setBusy(true)
    setError('')
    try {
      await onSend(id)
    } catch (e: unknown) {
      const why = e instanceof ApiError ? PROBLEMS[e.code ?? ''] : undefined
      setError(why ? why(noun) : 'That was not sent. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      {picks.length > 0 && (
        <>
          <p style={{ margin: '1rem 0 0' }}>Send it to a friend. Their bell tells them, and opens the {noun}.</p>
          <div className="friend-picks">
            {picks.map((f) => (
              <button key={f.id} type="button" className="btn btn-secondary" disabled={disabled || busy} onClick={() => send(f.id)}>
                Send to {f.name}
              </button>
            ))}
          </div>
        </>
      )}
      {sentTo.length > 0 && <p className="talk-note" role="status">Sent to {listNames(sentTo.map((p) => p.name))}.</p>}
      {error && <p className="error-message" role="alert" style={{ marginTop: '0.5rem' }}>{error}</p>}
    </>
  )
}

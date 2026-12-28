'use client'

import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import DisplayNameForm from '@/components/DisplayNameForm'
import { PeoplePictures, PersonAvatar } from '@/components/PersonAvatar'
import { api, type Friend, type FriendLink } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { formatShortDate } from '@/lib/date'
import { listNames } from '@/lib/talk'

const code = (e: unknown) => (e as { code?: string } | null)?.code

const PROBLEMS: Record<string, string> = {
  too_many_friend_links: 'You have 20 links waiting. Turn one off first.',
  too_many_friends: 'You have 200 friends, which is the most there can be.',
}

const names = (f: Friend, yours: boolean) => f.diaries.filter((d) => d.yours === yours).map((d) => d.name)

/** Removing a friend changes no diary, so the question says what they can still read. */
function removeQuestion(f: Friend): string {
  const mine = names(f, true)
  const theirs = names(f, false)
  return [
    `Remove ${f.name} from your friends? They aren’t told.`,
    mine.length > 0 &&
      `${f.name} can still read ${listNames(mine)}: change that on ${mine.length === 1 ? 'its Sharing page' : 'their Sharing pages'}.`,
    theirs.length > 0 && `You can still read ${listNames(theirs)}.`,
  ].filter(Boolean).join(' ')
}

/** Row 147: the people you can pick by name when you share something. */
export default function FriendsPage() {
  const { user, loading: authLoading, refreshUser } = useAuth()
  const router = useRouter()
  const [friends, setFriends] = useState<Friend[] | null>(null)
  const [links, setLinks] = useState<FriendLink[]>([])
  const [loadFailed, setLoadFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [needsName, setNeedsName] = useState(false)
  const [copied, setCopied] = useState<string | null>(null) // the link's id

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [authLoading, user, router])

  const userId = user?.id
  useEffect(() => {
    if (!userId) return
    let live = true
    api.friends.list().then(
      (found) => {
        if (!live) return
        setFriends(found.friends)
        setLinks(found.links)
      },
      () => { if (live) setLoadFailed(true) },
    )
    return () => { live = false }
  }, [userId, attempt])

  async function run(action: () => Promise<void>) {
    setError('')
    setBusy(true)
    try {
      await action()
    } catch (e: unknown) {
      if (code(e) === 'display_name_required') setNeedsName(true)
      else setError(PROBLEMS[code(e) ?? ''] ?? 'Something went wrong. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  const addSomeone = () =>
    run(async () => {
      const link = await api.friends.makeLink()
      setLinks((all) => [link, ...all])
    })

  const saveName = (name: string) =>
    run(async () => {
      await api.auth.updateProfile({ display_name: name })
      await refreshUser().catch(() => {}) // the name is saved; the header catches up later
      setNeedsName(false)
      await addSomeone()
    })

  const turnOff = (link: FriendLink) =>
    run(async () => {
      try {
        await api.friends.turnOffLink(link.id)
      } catch (e: unknown) {
        if (code(e) !== 'not_found') throw e
        setAttempt((n) => n + 1) // somebody accepted it meanwhile, or its week is over
      }
      setLinks((all) => all.filter((l) => l.id !== link.id))
    })

  const remove = (friend: Friend) => {
    if (!window.confirm(removeQuestion(friend))) return
    return run(async () => {
      try {
        await api.friends.remove(friend.id)
      } catch (e: unknown) {
        if (code(e) !== 'not_found') throw e // they removed you first
      }
      setFriends((all) => all && all.filter((f) => f.id !== friend.id))
    })
  }

  const url = (link: FriendLink) => `${window.location.origin}/s/${link.token}`

  async function copy(link: FriendLink) {
    try {
      await navigator.clipboard.writeText(url(link))
      setCopied(link.id)
    } catch {
      setError("Couldn't copy the link. Select it and copy it by hand.")
    }
  }

  async function share(link: FriendLink) {
    try {
      await navigator.share({ url: url(link) })
    } catch {
      // Cancelling the share sheet is not an error.
    }
  }

  if (authLoading || !user) return <div className="loading">Loading…</div>
  const canShare = typeof navigator !== 'undefined' && typeof navigator.share === 'function'

  return (
    <>
      <AppHeader back={{ href: '/profile', label: '← Profile' }} />
      <div className="page-container">
        <div className="page-header">
          <h1 className="page-title">Friends and family</h1>
        </div>
        <p style={{ marginBottom: '1.25rem' }}>
          Pick them by name when you share a diary. They see nothing of yours until you share it.
        </p>
        {error && <p className="error-message" role="alert" style={{ marginBottom: '1rem' }}>{error}</p>}
        {loadFailed ? (
          <p className="error-message" role="alert">
            Your friends could not be loaded.{' '}
            <button type="button" className="talk-link" onClick={() => { setLoadFailed(false); setAttempt((n) => n + 1) }}>
              Try again
            </button>
          </p>
        ) : !friends ? (
          <p>Loading…</p>
        ) : (
          <>
            <section className="card profile-section" aria-label="Your friends">
              {friends.length === 0 ? (
                <p>Nobody yet. Add someone, and send them the link.</p>
              ) : (
                <PeoplePictures>
                  <ul className="friend-list">
                    {friends.map((f) => {
                      const mine = names(f, true)
                      const theirs = names(f, false)
                      return (
                        <li key={f.id}>
                          <PersonAvatar person={f} size={36} />
                          <span className="friend-name">
                            <span>{f.name}</span>
                            {!f.has_name && <small>Hasn’t filled in their name yet</small>}
                            {mine.length > 0 && <small>In {listNames(mine)}</small>}
                            {theirs.length > 0 && <small>Shares {listNames(theirs)} with you</small>}
                          </span>
                          <button type="button" className="btn btn-secondary" aria-label={`Remove ${f.name}`} disabled={busy} onClick={() => remove(f)}>
                            Remove
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                </PeoplePictures>
              )}
            </section>

            {needsName ? (
              <DisplayNameForm
                label="Your name, as your friends will see it"
                submitLabel="Save and make link"
                busy={busy}
                autoFocus
                onSubmit={saveName}
                onCancel={() => setNeedsName(false)}
              />
            ) : (
              <button type="button" className="btn btn-primary" disabled={busy} onClick={addSomeone}>
                Add someone
              </button>
            )}

            {links.map((link) => (
              <section key={link.id} className="card profile-section" aria-label="A link that is waiting" style={{ marginTop: '1.25rem' }}>
                <p>Send this link to the person you want to add. It works for one person, until {formatShortDate(link.expires_at)}.</p>
                <input type="text" readOnly value={url(link)} aria-label="Friend link" onFocus={(e) => e.target.select()} />
                <div className="friend-picks">
                  <button type="button" className="btn btn-secondary" onClick={() => copy(link)}>
                    {copied === link.id ? 'Copied' : 'Copy link'}
                  </button>
                  {canShare && (
                    <button type="button" className="btn btn-secondary" onClick={() => share(link)}>Share…</button>
                  )}
                  <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => turnOff(link)}>
                    Turn off
                  </button>
                </div>
              </section>
            ))}
          </>
        )}
      </div>
    </>
  )
}

'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import Avatar from '@/components/Avatar'
import DisplayNameForm from '@/components/DisplayNameForm'
import { api, type FriendLinkLook } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'

const code = (e: unknown) => (e as { code?: string } | null)?.code

const PROBLEMS: Record<string, string> = {
  link_inactive: 'This link isn’t working any more. Ask for a new one.',
  too_many_friends: 'One of you has 200 friends, which is the most there can be.',
}
const inWords = (e: unknown) => PROBLEMS[code(e) ?? ''] ?? 'Something went wrong. Please try again.'

/** Row 147: somebody's friend link. Signed out it says nothing about whose it is. */
export default function FriendLanding({ token }: { token: string }) {
  const { user, loading, refreshUser } = useAuth()
  const router = useRouter()
  const [look, setLook] = useState<FriendLinkLook | null>(null)
  const [dead, setDead] = useState<string | null>(null) // why there is nobody to show
  const [problem, setProblem] = useState<string | null>(null)
  const [needsName, setNeedsName] = useState(false)
  const [accepted, setAccepted] = useState(false)
  const [busy, setBusy] = useState(false)

  const userId = user?.id
  useEffect(() => {
    if (loading || !userId) return
    let live = true
    api.friends.look(token).then(
      (found) => { if (live) setLook(found) },
      (e: unknown) => { if (live) setDead(inWords(e)) },
    )
    return () => { live = false }
  }, [loading, userId, token])

  async function accept(name?: string) {
    setProblem(null)
    setBusy(true)
    try {
      if (name) {
        await api.auth.updateProfile({ display_name: name })
        await refreshUser().catch(() => {}) // the name is saved; the header catches up later
      }
      await api.friends.accept(token)
      setAccepted(true)
    } catch (e: unknown) {
      if (code(e) === 'display_name_required') setNeedsName(true)
      else setProblem(inWords(e))
    } finally {
      setBusy(false)
    }
  }

  const next = encodeURIComponent(`/s/${token}`)
  const list = <p><Link href="/profile/friends">Friends and family</Link></p>

  let body: React.ReactNode
  if (loading) {
    body = <div className="loading">Loading…</div>
  } else if (!user) {
    body = (
      <>
        <p>Somebody wants to add you on Perfect Day. To see who, please sign in.</p>
        <p style={{ marginTop: '1rem', display: 'flex', gap: '1rem' }}>
          <Link href={`/login?next=${next}`}>Sign in</Link>
          <Link href={`/register?next=${next}`}>Create an account</Link>
        </p>
      </>
    )
  } else if (dead) {
    body = <p>{dead}</p>
  } else if (!look) {
    body = <div className="loading">Loading…</div>
  } else if (look.state === 'own') {
    body = <p>This is your link. Send it to the person you want to add.</p>
  } else if (accepted || look.state === 'friends') {
    body = (
      <>
        <p>{`You and ${look.person.name} are ${accepted ? 'friends now' : 'already friends'}.`}</p>
        {list}
      </>
    )
  } else {
    body = (
      <>
        <Avatar avatar={look.person.avatar} email={look.person.name} photoUrl={look.picture} size={72} />
        <p style={{ marginTop: '1rem' }}>{`${look.person.name} wants to add you on Perfect Day.`}</p>
        <p>You each see the other’s name and picture, nothing else.</p>
        {problem && <p className="error-message" role="alert">{problem}</p>}
        {needsName ? (
          <DisplayNameForm
            label={`Your name, as ${look.person.name} will see it`}
            submitLabel="Save and accept"
            busy={busy}
            autoFocus
            onSubmit={accept}
            onCancel={() => setNeedsName(false)}
          />
        ) : (
          <div className="friend-picks">
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => accept()}>Accept</button>
            <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => router.replace('/')}>Not now</button>
          </div>
        )}
      </>
    )
  }

  return (
    <main className="container" style={{ maxWidth: 420, paddingTop: '4rem' }}>
      <div className="card">{body}</div>
    </main>
  )
}

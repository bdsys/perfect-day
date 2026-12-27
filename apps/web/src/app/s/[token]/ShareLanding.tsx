'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { api, ApiError } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { UNAVAILABLE, type PublicPhotoShareData } from '@/lib/publicApi'

interface Props {
  token: string
  /** What the server saw: the share, null for a dead link, or UNAVAILABLE. */
  initial: PublicPhotoShareData | null | typeof UNAVAILABLE
}

const INACTIVE = "This link isn't working any more."
const ALREADY_OPENED = 'These photos were already opened.'
const BOX_FULL = 'Your photo inbox is full. Add or delete some photos first.'

const STORAGE_FULL =
  "Your photo storage doesn't have room for these photos. Delete some photos you don't need, then open this link again."

const CLAIM_COPY: Record<string, string> = {
  already_opened: ALREADY_OPENED,
  own_link: 'This is your link. Send it to the person you want to have these photos.',
  link_inactive: INACTIVE,
  nothing_left: "These photos aren't available any more.",
  box_full: BOX_FULL,
  tier_limit: STORAGE_FULL,
}

export function invitation(name: string | null, n: number): string {
  const who = name || 'Someone'
  const what = n === 1 ? '1 photo' : `${n} photos`
  return `${who} sent you ${what}. To see ${n === 1 ? 'it' : 'them'}, please sign in. We keep children's photos private.`
}

/** Signed out: who sent how many, and sign in. Signed in: take the photos and go to them. */
export default function ShareLanding({ token, initial }: Props) {
  const { user, loading } = useAuth()
  const router = useRouter()
  const [problem, setProblem] = useState<string | null>(null)

  const userId = user ? (user as { id: string }).id : null
  useEffect(() => {
    if (loading || !userId) return
    let cancelled = false
    api.photoShares
      .claim(token)
      .then(({ received, of }) => {
        if (cancelled) return
        router.replace(received < of ? `/photo-inbox?got=${received}&of=${of}` : '/photo-inbox')
      })
      .catch((err: unknown) => {
        if (cancelled) return
        const code = err instanceof ApiError ? err.code : undefined
        if (code === 'already_yours') {
          router.replace('/photo-inbox')
          return
        }
        setProblem((code && CLAIM_COPY[code]) || 'Something went wrong. Please try again.')
      })
    return () => {
      cancelled = true
    }
  }, [loading, userId, token, router])

  const next = encodeURIComponent(`/s/${token}`)

  let body: React.ReactNode
  if (loading) {
    body = <div className="loading">Loading…</div>
  } else if (user) {
    body = problem ? (
      <>
        <p>{problem}</p>
        {problem === BOX_FULL && <p><Link href="/photo-inbox">Open your photo inbox</Link></p>}
        {problem === STORAGE_FULL && <p><Link href="/photos">Open your photos</Link></p>}
      </>
    ) : (
      <div className="loading">Getting your photos…</div>
    )
  } else if (initial === UNAVAILABLE) {
    body = <p>Please try again in a minute.</p>
  } else if (initial === null) {
    body = <p>{INACTIVE}</p>
  } else if (initial.state === 'opened') {
    body = <p>{ALREADY_OPENED}</p>
  } else {
    body = (
      <>
        <p>{invitation(initial.shared_by, initial.photo_count)}</p>
        <p style={{ marginTop: '1rem', display: 'flex', gap: '1rem' }}>
          <Link href={`/login?next=${next}`}>Sign in</Link>
          <Link href={`/register?next=${next}`}>Create an account</Link>
        </p>
      </>
    )
  }

  return (
    <main className="container" style={{ maxWidth: 420, paddingTop: '4rem' }}>
      <div className="card">{body}</div>
    </main>
  )
}

'use client'

import { Suspense, useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import { api, type Diary, type MyPlan } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { googleStatusMessage } from '@/lib/googleStatus'
import AppHeader from '@/components/AppHeader'
import ConfirmEmailReminder from '@/components/ConfirmEmailReminder'
import GuestPhotosBanner from '@/components/GuestPhotosBanner'
import { PeoplePictures, PersonAvatar } from '@/components/PersonAvatar'
import PlanBadge from '@/components/PlanBadge'
import LimitNote from '@/components/LimitNote'
import { diaryLimitNote, formatResetDate, peopleCounter } from '@/lib/plan'
import { plural } from '@/lib/talk'

function GoogleStatusBanner() {
  const searchParams = useSearchParams()
  const msg = googleStatusMessage({
    status: searchParams.get('google'),
    missing: searchParams.get('missing'),
    reason: searchParams.get('reason'),
    expected: searchParams.get('expected'),
  })
  if (!msg) return null
  return (
    <p className={msg.isError ? 'error-message' : 'success-message'} style={{ marginBottom: '1rem' }}>
      {msg.text}
    </p>
  )
}

/** Every limit on the person's own plan, shown when the badge is tapped. */
function planDetails(plan: MyPlan) {
  const details = [
    { label: 'Diaries', text: `${Math.max(0, plan.diaries_limit - plan.diaries_used)} of ${plan.diaries_limit} left` },
  ]
  if (plan.ai_drafts_limit != null) {
    const left = plan.ai_drafts_left ?? Math.max(0, plan.ai_drafts_limit - plan.ai_drafts_used)
    details.push({
      label: 'AI drafts',
      text: `${left} of ${plan.ai_drafts_limit} left · resets ${formatResetDate(plan.resets_on)}`,
    })
  }
  details.push({
    label: 'Photos per entry',
    text: plan.photos_per_entry == null ? 'Unlimited' : String(plan.photos_per_entry),
  })
  details.push({
    label: 'People per diary',
    text: plan.people_per_diary == null ? 'Unlimited' : String(plan.people_per_diary),
  })
  return details
}

/** A diary of yours: that you own it, who sees it, what they said since you last opened it. */
function OwnCard({ diary: d, plan }: { diary: Diary; plan: MyPlan | null }) {
  const comments = d.new_comments ?? 0
  const reactions = d.new_reactions ?? 0
  const people = d.people != null && d.people.used > 0 ? ` · ${peopleCounter(d.people.used, d.people.limit)}` : ''
  return (
    <div className="diary-item">
      {d.guest_photos && <GuestPhotosBanner diaryId={d.id} waiting={d.guest_photos} />}
      <Link href={`/diaries/${d.id}`} className="card diary-card">
        <span className="diary-card-main">
          <strong>{d.name}</strong>
          <small>{`You own this${people}`}</small>
          {plan?.read_only_diary_ids.includes(d.id) && <small>Read-only on the {plan.plan_name} plan</small>}
          {(comments > 0 || reactions > 0) && (
            <span className="diary-card-tags">
              {comments > 0 && <span className="new-tag">{plural(comments, 'new comment')}</span>}
              {reactions > 0 && <span className="new-tag">{plural(reactions, 'reaction')}</span>}
            </span>
          )}
        </span>
      </Link>
    </div>
  )
}

/** Someone else's diary: whose, what you can do there now, and what you haven't seen. */
function SharedCard({ diary: d }: { diary: Diary }) {
  const fresh = d.new_entries ?? 0
  const photos = d.new_photos ?? 0
  const canEdit = d.role === 'editor'
  return (
    <div className="diary-item">
      {d.guest_photos && <GuestPhotosBanner diaryId={d.id} waiting={d.guest_photos} />}
      <Link href={`/diaries/${d.id}`} className="card diary-card">
        <PersonAvatar person={d.owner ?? { id: '', name: d.owner_name, avatar: { kind: 'initial' } }} size={36} />
        <span className="diary-card-main">
          <strong>{d.name}</strong>
          <small>{`Shared by ${d.owner_name}`}</small>
          <span className="diary-card-tags">
            <span className={`access-tag${canEdit ? ' can-edit' : ''}`}>{canEdit ? 'Can edit' : 'Can view'}</span>
            {fresh > 0 && <span className="new-tag">{`${fresh} new ${fresh === 1 ? 'entry' : 'entries'}`}</span>}
            {photos > 0 && <span className="new-tag">{plural(photos, 'new photo')}</span>}
          </span>
        </span>
      </Link>
    </div>
  )
}

export default function DiariesPage() {
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()
  const [diaries, setDiaries] = useState<Diary[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [plan, setPlan] = useState<MyPlan | null>(null)

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace('/login')
    }
  }, [user, authLoading, router])

  useEffect(() => {
    if (user) {
      api.diaries.list()
        .then(setDiaries)
        .catch((e) => setError(e.message))
        .finally(() => setLoading(false))
      // The page works without the plan; it only adds the badge and the gray-out.
      api.auth.myPlan().then(setPlan).catch(() => {})
    }
  }, [user])

  // Someone who was only invited owns nothing yet: no plan chrome, just what was shared with them.
  const own = diaries.filter((d) => d.role === 'owner')
  const shared = diaries.filter((d) => d.role !== 'owner')
  const ownsNone = diaries.length > 0 && own.length === 0
  // Nothing that invites creating a diary shows until the list says whether they own one.
  const showPlanChrome = !loading && !ownsNone
  const atLimit = showPlanChrome && plan != null && plan.diaries_used >= plan.diaries_limit

  if (authLoading) return <div className="loading">Loading…</div>
  if (!user) return null

  return (
    <>
      <AppHeader />
      <div className="container" style={{ paddingTop: '1.5rem' }}>
        <ConfirmEmailReminder />
        {error && <p className="error-message" style={{ marginBottom: '1rem' }}>{error}</p>}
        <Suspense>
          <GoogleStatusBanner />
        </Suspense>

        {loading && <div className="loading">Loading…</div>}

        {showPlanChrome && (
          <section aria-labelledby="your-diaries" className="diary-section">
            <div className="diary-section-head">
              <h1 id="your-diaries" className="page-title">Your diaries</h1>
              {atLimit ? (
                <button type="button" className="btn btn-primary" disabled aria-describedby="diary-limit-note">New diary</button>
              ) : (
                <Link href="/diaries/new" className="btn btn-primary">New diary</Link>
              )}
            </div>
            {plan?.tier === 'free' && (
              <div style={{ marginBottom: '0.75rem' }}>
                <PlanBadge label="Diaries" used={plan.diaries_used} limit={plan.diaries_limit} details={planDetails(plan)} />
              </div>
            )}
            {atLimit && plan && <LimitNote id="diary-limit-note">{diaryLimitNote(plan.plan_name, plan.diaries_limit)}</LimitNote>}
            {own.length === 0 ? (
              <div className="empty-state">
                <p>No diaries yet. Create your first one above.</p>
              </div>
            ) : (
              own.map((d) => <OwnCard key={d.id} diary={d} plan={plan} />)
            )}
            <div className="page-actions">
              <Link href="/photos" className="btn btn-secondary">Photos</Link>
              <Link href="/diaries/restore" className="btn btn-secondary">Deleted diaries</Link>
            </div>
          </section>
        )}

        {shared.length > 0 && (
          <section aria-labelledby="shared-diaries" className="diary-section">
            <div className="diary-section-head">
              <h2 id="shared-diaries" className="page-title">Shared with you</h2>
            </div>
            <PeoplePictures>
              {shared.map((d) => <SharedCard key={d.id} diary={d} />)}
            </PeoplePictures>
          </section>
        )}

        {ownsNone && (
          <p style={{ marginTop: '1.5rem', color: 'var(--text-muted)' }}>
            Want a diary of your own? <Link href="/diaries/new">Create one</Link>
          </p>
        )}
      </div>
    </>
  )
}

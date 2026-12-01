'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useParams, useRouter } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import PartyFormFields, { EMPTY_PARTY_FORM, formToBody, partyFormReady } from '@/components/PartyFormFields'
import { api, type Diary, type PartySummary } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { formatClockTime, formatListDate } from '@/lib/date'
import { partyErrorMessage } from '@/lib/partyErrors'
import { limitMessage, readOnlyBanner } from '@/lib/plan'

// On this page a 404 is the diary itself (gone, or no longer shared with you).
const LOAD_ERROR_COPY = { not_found: "This diary isn't available any more." }

export default function InvitationsPage() {
  const { diaryId } = useParams<{ diaryId: string }>()
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()
  const [diary, setDiary] = useState<Diary | null>(null)
  const [parties, setParties] = useState<PartySummary[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [showForm, setShowForm] = useState(false)
  const [form, setForm] = useState(EMPTY_PARTY_FORM)

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [user, authLoading, router])

  const userId = user?.id
  useEffect(() => {
    if (!userId || !diaryId) return
    ;(async () => {
      try {
        const [d, p] = await Promise.all([api.diaries.get(diaryId), api.parties.list(diaryId)])
        setDiary(d)
        setParties(p)
      } catch (e: unknown) {
        setError(partyErrorMessage(e, 'Failed to load invitations', LOAD_ERROR_COPY))
      } finally {
        setLoading(false)
      }
    })()
  }, [userId, diaryId])

  async function create(ev: React.FormEvent) {
    ev.preventDefault()
    setError('')
    setBusy(true)
    try {
      const made = await api.parties.create(diaryId, formToBody(form, false))
      router.push(`/diaries/${diaryId}/invitations/${made.id}`)
    } catch (e: unknown) {
      setError(limitMessage(e, diary?.plan) ?? partyErrorMessage(e))
      setBusy(false)
    }
  }

  if (authLoading || loading) return <div className="loading">Loading…</div>
  if (!user) return null

  const manager = diary != null && diary.role !== 'viewer'
  const readOnly = manager && (diary?.plan?.read_only ?? false)

  return (
    <>
      <AppHeader />
      <div className="container" style={{ paddingTop: '1.5rem' }}>
        <p>
          <Link href={`/diaries/${diaryId}`}>← {diary?.name ?? 'Diary'}</Link>
        </p>
        <h1 className="page-title">Invitations</h1>
        {error && <p className="error-message" role="alert" style={{ marginBottom: '1rem' }}>{error}</p>}
        {readOnly && (
          <div className="error-message" style={{ marginBottom: '1rem' }}>
            <p style={{ margin: 0 }}>{readOnlyBanner(diary?.plan?.plan_name ?? null)}</p>
            <Link href="/plans" className="plan-upgrade">Upgrade now</Link>
          </div>
        )}

        {manager && !showForm && (
          <button type="button" className="btn btn-primary" style={{ marginBottom: '1rem' }} disabled={readOnly} onClick={() => setShowForm(true)}>
            New invitation
          </button>
        )}
        {manager && showForm && (
          <form onSubmit={create} aria-label="New invitation" style={{ marginBottom: '1.5rem' }}>
            <PartyFormFields value={form} onChange={setForm} />
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button type="submit" className="btn btn-primary" disabled={busy || !partyFormReady(form)}>
                Make invitation
              </button>
              <button type="button" className="btn btn-secondary" onClick={() => setShowForm(false)}>Cancel</button>
            </div>
          </form>
        )}

        {parties.length === 0 ? (
          <p>No invitations yet.</p>
        ) : (
          <ul style={{ listStyle: 'none', padding: 0 }}>
            {parties.map((p) => (
              <li key={p.id} style={{ marginBottom: '0.5rem' }}>
                <Link href={`/diaries/${diaryId}/invitations/${p.id}`}>
                  {`${p.title} · ${formatListDate(p.party_date)} · ${formatClockTime(p.start_time)}`}
                  {manager && ` · ${p.status === 'published' ? 'Published' : 'Draft'}`}
                  {p.cancelled && ' · Cancelled'}
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  )
}

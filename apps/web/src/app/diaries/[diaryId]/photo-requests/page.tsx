'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useParams, useRouter } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import DisplayNameForm from '@/components/DisplayNameForm'
import { api, ApiError, type Diary, type PhotoRequest } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { dateInZone, formatListDate } from '@/lib/date'
import { partyErrorMessage } from '@/lib/partyErrors'
import { limitMessage, readOnlyBanner } from '@/lib/plan'
import { ownerLabel } from '@/lib/ownerName'

const LOAD_ERROR_COPY = { not_found: "This diary isn't available any more." }

export default function PhotoRequestsPage() {
  const { diaryId } = useParams<{ diaryId: string }>()
  const { user, loading: authLoading, refreshUser } = useAuth()
  const router = useRouter()
  const [diary, setDiary] = useState<Diary | null>(null)
  const [requests, setRequests] = useState<PhotoRequest[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [day, setDay] = useState('')
  const [copied, setCopied] = useState<string | null>(null)
  // 'owner': the signed-in owner is asked for a name; 'editor': told to ask the owner.
  const [needsName, setNeedsName] = useState<'owner' | 'editor' | null>(null)

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [user, authLoading, router])

  const userId = user?.id
  useEffect(() => {
    if (!userId || !diaryId) return
    ;(async () => {
      try {
        const d = await api.diaries.get(diaryId)
        setDiary(d)
        setDay(dateInZone(new Date(), d.timezone))
        if (d.role !== 'viewer') setRequests(await api.photoRequests.list(diaryId))
      } catch (e: unknown) {
        setError(partyErrorMessage(e, 'Failed to load the links', LOAD_ERROR_COPY))
      } finally {
        setLoading(false)
      }
    })()
  }, [userId, diaryId])

  async function make(): Promise<void> {
    setError('')
    setBusy(true)
    try {
      const made = await api.photoRequests.create(diaryId, day)
      setRequests((cur) => [...cur, made])
      setNeedsName(null)
    } catch (e: unknown) {
      if (e instanceof ApiError && e.code === 'display_name_required') {
        setNeedsName(e.details?.caller_is_owner ? 'owner' : 'editor')
      } else if (e instanceof ApiError && e.code === 'invalid_day') {
        setError("That day hasn't happened yet. Pick today or an earlier day.")
      } else {
        setError(limitMessage(e, diary?.plan) ?? partyErrorMessage(e))
      }
    } finally {
      setBusy(false)
    }
  }

  async function saveNameAndMake(name: string) {
    setError('')
    setBusy(true)
    try {
      await api.auth.updateProfile({ display_name: name })
      refreshUser().catch(() => undefined)
    } catch (e: unknown) {
      setError(partyErrorMessage(e))
      setBusy(false)
      return
    }
    setBusy(false)
    await make()
  }

  async function turnOff(r: PhotoRequest) {
    if (!window.confirm("People with the link won't be able to open it any more. Photos already sent stay in Photos from guests.")) return
    setError('')
    setBusy(true)
    try {
      await api.photoRequests.remove(r.id)
      setRequests((cur) => cur.filter((x) => x.id !== r.id))
    } catch (e: unknown) {
      setError(partyErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  async function copy(r: PhotoRequest) {
    try {
      await navigator.clipboard.writeText(`${window.location.origin}${r.link.path}`)
      setCopied(r.id)
    } catch {
      setError("Couldn't copy the link. Select it and copy it by hand.")
    }
  }

  if (authLoading || loading) return <div className="loading">Loading…</div>
  if (!user) return null

  const manager = diary != null && diary.role !== 'viewer'
  const readOnly = manager && (diary?.plan?.read_only ?? false)
  const today = diary ? dateInZone(new Date(), diary.timezone) : ''

  return (
    <>
      <AppHeader />
      <div className="container" style={{ paddingTop: '1.5rem' }}>
        <p>
          <Link href={`/diaries/${diaryId}`}>← {diary?.name ?? 'Diary'}</Link>
        </p>
        <h1 className="page-title">Ask for photos</h1>
        {error && <p className="error-message" role="alert" style={{ marginBottom: '1rem' }}>{error}</p>}
        {diary && !manager && <p>You can&apos;t ask for photos on this diary.</p>}
        {readOnly && (
          <div className="error-message" style={{ marginBottom: '1rem' }}>
            <p style={{ margin: 0 }}>{readOnlyBanner(diary?.plan?.plan_name ?? null)}</p>
            <Link href="/plans" className="plan-upgrade">Upgrade now</Link>
          </div>
        )}

        {manager && (
          <>
            <p>Make a link for a day, and send it to anyone you&apos;d like photos from. They don&apos;t need an account.</p>
            <form
              aria-label="Ask for photos"
              onSubmit={(ev) => { ev.preventDefault(); void make() }}
              style={{ marginBottom: '1.5rem' }}
            >
              <label>
                Which day?
                <input type="date" value={day} max={today} required onChange={(e) => setDay(e.target.value)} />
              </label>
              <button type="submit" className="btn btn-primary" disabled={busy || readOnly || !day}>
                Make link
              </button>
            </form>
            {needsName === 'editor' && (
              <p role="status">{`Ask ${ownerLabel(diary?.owner_name)} to make this link. Perfect Day will ask them for their name.`}</p>
            )}
            {needsName === 'owner' && (
              <DisplayNameForm submitLabel="Save and make link" busy={busy} onSubmit={saveNameAndMake} />
            )}

            {requests.length === 0 ? (
              <p>No links are open.</p>
            ) : (
              <ul style={{ listStyle: 'none', padding: 0 }}>
                {requests.map((r) => {
                  const label = formatListDate(r.day)
                  return (
                    <li key={r.id} className="card" style={{ marginBottom: '0.75rem' }}>
                      <p style={{ margin: 0, fontWeight: 600 }}>{label}</p>
                      <p style={{ margin: '0 0 0.5rem' }}>{`Works until ${formatListDate(dateInZone(r.expires_at, diary?.timezone ?? 'UTC'))}`}</p>
                      <input type="text" readOnly value={`${window.location.origin}${r.link.path}`} aria-label={`Link for ${label}`} onFocus={(e) => e.target.select()} />
                      <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
                        <button type="button" className="btn btn-secondary" onClick={() => copy(r)}>
                          {copied === r.id ? 'Copied' : 'Copy link'}
                        </button>
                        <button type="button" className="btn btn-secondary" onClick={() => turnOff(r)} disabled={busy}>
                          Turn link off
                        </button>
                      </div>
                    </li>
                  )
                })}
              </ul>
            )}
          </>
        )}
      </div>
    </>
  )
}

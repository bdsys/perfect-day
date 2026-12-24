'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import AppHeader from '@/components/AppHeader'
import { useParams, useRouter } from 'next/navigation'
import { api, type Diary, type Entry, ApiError } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { limitMessage, readOnlyBanner } from '@/lib/plan'

function formatDate(d: string) {
  return new Date(d + 'T00:00:00').toLocaleDateString(undefined, {
    weekday: 'long',
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  })
}

/** "Erased in 12 days": the server erases once a night, so the last day is "within a day". */
function whenErased(erasesAt: string): string {
  const days = Math.ceil((new Date(erasesAt).getTime() - Date.now()) / 86_400_000)
  return days > 1 ? `Erased in ${days} days` : 'Erased within a day'
}

export default function EntryRestorePage() {
  const { diaryId } = useParams<{ diaryId: string }>()
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()
  const [diary, setDiary] = useState<Diary | null>(null)
  const [entries, setEntries] = useState<Entry[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [readOnly, setReadOnly] = useState(false)
  const [restoring, setRestoring] = useState<string | null>(null)

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [user, authLoading, router])

  useEffect(() => {
    if (!user || !diaryId) return
    Promise.all([api.diaries.get(diaryId), api.entries.listTrash(diaryId)])
      .then(([d, e]) => {
        setDiary(d)
        setEntries(e)
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [user, diaryId])

  async function handleRestore(id: string) {
    setRestoring(id)
    setError('')
    setReadOnly(false)
    try {
      await api.entries.restore(id)
      setEntries((prev) => prev.filter((e) => e.id !== id))
    } catch (e: unknown) {
      // Manual entries are unlimited: the only plan reason a restore fails is a read-only diary.
      if (e instanceof ApiError && e.code === 'tier_limit' && e.details?.source === 'diary_read_only') {
        setReadOnly(true)
      } else {
        setError(limitMessage(e, diary?.plan) ?? (e instanceof Error ? e.message : 'Restore failed'))
      }
    } finally {
      setRestoring(null)
    }
  }

  if (authLoading || loading) return <div className="loading">Loading…</div>
  if (!user) return null

  return (
    <>
      <AppHeader back={{ href: `/diaries/${diaryId}`, label: `← ${diary?.name ?? 'Diary'}` }} />
      <div className="container" style={{ paddingTop: '1.5rem' }}>
        <div className="page-header">
          <h1 className="page-title">Deleted entries</h1>
        </div>

        {error && <p className="error-message" style={{ marginBottom: '1rem' }}>{error}</p>}

        {readOnly && (
          <div className="error-message" style={{ marginBottom: '1rem' }}>
            {readOnlyBanner(diary?.plan?.plan_name ?? null)}{' '}
            <Link href="/plans" style={{ textDecoration: 'underline' }}>Upgrade now</Link>
          </div>
        )}

        {entries.length === 0 ? (
          <div className="empty-state">
            <p>No deleted entries. A deleted entry stays here for 30 days.</p>
          </div>
        ) : (
          <div>
            <p style={{ color: 'var(--text-muted)', marginBottom: '1rem' }}>
              You can restore an entry until it’s erased. After that it’s gone for good. Its photos
              stay in the photo library.
            </p>
            {entries.map((e) => {
              return (
                <div key={e.id} className="card" style={{ marginBottom: '0.75rem', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <div>
                    <div style={{ fontWeight: 600, fontSize: '1rem' }}>{e.title ?? '(no title)'}</div>
                    <div style={{ fontSize: '0.875rem', color: 'var(--text-muted)', marginTop: '0.25rem' }}>
                      {formatDate(e.entry_date)}
                    </div>
                    <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginTop: '0.125rem' }}>
                      Deleted {new Date(e.deleted_at!).toLocaleDateString()}
                      {e.erases_at && ` · ${whenErased(e.erases_at)}`}
                    </div>
                  </div>
                  <button
                    className="btn btn-secondary"
                    onClick={() => handleRestore(e.id)}
                    disabled={restoring === e.id}
                  >
                    {restoring === e.id ? 'Restoring…' : 'Restore'}
                  </button>
                </div>
              )
            })}
          </div>
        )}
      </div>
    </>
  )
}

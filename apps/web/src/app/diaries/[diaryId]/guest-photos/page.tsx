'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useParams, useRouter } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import GuestPhotoCard from '@/components/GuestPhotoCard'
import { api, type Diary, type GuestPhoto } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { partyErrorMessage } from '@/lib/partyErrors'
import { readOnlyBanner } from '@/lib/plan'

const LOAD_ERROR_COPY = { not_found: "This diary isn't available any more." }

export default function GuestPhotosPage() {
  const { diaryId } = useParams<{ diaryId: string }>()
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()
  const [diary, setDiary] = useState<Diary | null>(null)
  const [photos, setPhotos] = useState<GuestPhoto[]>([])
  const [processing, setProcessing] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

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
        if (d.role !== 'viewer') {
          const r = await api.guestPhotos.list(diaryId)
          setPhotos(r.photos)
          setProcessing(r.processing)
        }
      } catch (e: unknown) {
        setError(partyErrorMessage(e, 'Failed to load the photos', LOAD_ERROR_COPY))
      } finally {
        setLoading(false)
      }
    })()
  }, [userId, diaryId])

  if (authLoading || loading) return <div className="loading">Loading…</div>
  if (!user) return null

  const manager = diary != null && diary.role !== 'viewer'
  const readOnly = manager && (diary?.plan?.read_only ?? false)
  const plan = diary?.plan ?? null

  return (
    <>
      <AppHeader />
      <div className="container" style={{ paddingTop: '1.5rem' }}>
        <p>
          <Link href={`/diaries/${diaryId}`}>← {diary?.name ?? 'Diary'}</Link>
        </p>
        <h1 className="page-title">Photos from guests</h1>
        {error && <p className="error-message" role="alert" style={{ marginBottom: '1rem' }}>{error}</p>}
        {diary && !manager && <p>You can&apos;t review photos on this diary.</p>}
        {readOnly && (
          <div className="error-message" style={{ marginBottom: '1rem' }}>
            <p style={{ margin: 0 }}>{readOnlyBanner(plan?.plan_name ?? null)}</p>
            <Link href="/plans" className="plan-upgrade">Upgrade now</Link>
          </div>
        )}
        {manager && (
          <>
            {photos.length === 0 && <p>No photos are waiting.</p>}
            {processing > 0 && <p>{`${processing} more ${processing === 1 ? 'is' : 'are'} getting ready.`}</p>}
            {photos.map((p) => (
              <GuestPhotoCard
                key={p.id}
                photo={p}
                diaryId={diaryId}
                readOnly={readOnly}
                plan={plan}
                onGone={(id) => setPhotos((cur) => cur.filter((x) => x.id !== id))}
              />
            ))}
          </>
        )}
      </div>
    </>
  )
}

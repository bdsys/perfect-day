'use client'

import { useEffect, useState } from 'react'
import AppHeader from '@/components/AppHeader'
import { useParams, useRouter } from 'next/navigation'
import { api, type RuleCondition, type RuleOptions, type RuleSharing } from '@/lib/api'
import { limitMessage } from '@/lib/plan'
import { useAuth } from '@/lib/auth-context'
import { RuleForm } from '@/components/RuleForm'

export default function NewRulePage() {
  const { diaryId } = useParams<{ diaryId: string }>()
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  // Row 108: signed out, go to sign-in and come back here, not a blank page.
  useEffect(() => {
    if (!authLoading && !user) {
      router.replace(`/login?next=${encodeURIComponent(`/diaries/${diaryId}/rules/new`)}`)
    }
  }, [user, authLoading, router, diaryId])

  if (!user) return null

  async function handleSave(name: string, condition: RuleCondition, options: RuleOptions, sharing: RuleSharing) {
    setSaving(true)
    setError('')
    try {
      await api.rules.create(diaryId, { name, condition, options, sharing })
      router.push(`/diaries/${diaryId}/rules`)
    } catch (e: unknown) {
      setError(limitMessage(e) ?? (e instanceof Error ? e.message : 'Failed to save rule'))
      setSaving(false)
    }
  }

  return (
    <>
      <AppHeader back={{ href: `/diaries/${diaryId}/rules`, label: '← Rules' }} />
      <div className="container" style={{ paddingTop: '1.5rem', maxWidth: 720 }}>
        <h1 className="page-title">New Auto-Creation Rule</h1>
        {error && <p className="error-message" style={{ marginBottom: '1rem' }}>{error}</p>}
        <RuleForm diaryId={diaryId} saving={saving} onSave={handleSave} />
      </div>
    </>
  )
}

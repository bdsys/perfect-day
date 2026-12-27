'use client'

import { useEffect, useState } from 'react'
import AppHeader from '@/components/AppHeader'
import { useParams, useRouter } from 'next/navigation'
import { api, type Diary } from '@/lib/api'
import { birthDateMessage } from '@/lib/birthDate'
import { limitMessage } from '@/lib/plan'
import { useAuth } from '@/lib/auth-context'
import CalendarsCard from '@/components/CalendarsCard'
import { ChildsDays } from '@/components/ChildsDays'
import { DiaryForm, type DiaryFormValues } from '@/components/DiaryForm'

export default function DiarySettingsPage() {
  const { diaryId } = useParams<{ diaryId: string }>()
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()
  const [diary, setDiary] = useState<Diary | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [scanEnabled, setScanEnabled] = useState(true)
  const [scanToggling, setScanToggling] = useState(false)
  // True only while the diary's name rule exists, is on and has not been edited.
  const [nameRuleOn, setNameRuleOn] = useState(false)

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [user, authLoading, router])

  useEffect(() => {
    if (!user || !diaryId) return
    api.diaries.get(diaryId)
      .then((d) => {
        setDiary(d)
        setScanEnabled(d.scan_enabled)
        setLoading(false)
      })
      .catch(() => setLoading(false))
  }, [user, diaryId])

  useEffect(() => {
    if (!user || !diaryId) return
    // Only the owner may list rules (403 for others). Any failure just hides the text.
    api.rules.list(diaryId)
      .then((rules) =>
        setNameRuleOn(rules.some((r) => r.source === 'auto_name' && r.enabled && !r.conditions_edited)),
      )
      .catch(() => setNameRuleOn(false))
  }, [user, diaryId])

  async function handleSave(values: DiaryFormValues) {
    if (!diary) return
    setSaving(true)
    setError('')
    try {
      await api.diaries.patch(diary.id, values)
      router.push(`/diaries/${diary.id}`)
    } catch (e: unknown) {
      setError(limitMessage(e, diary.plan) ?? birthDateMessage(e) ?? (e instanceof Error ? e.message : 'Failed to save settings'))
      setSaving(false)
    }
  }

  async function handleScanToggle(enabled: boolean) {
    if (!diary) return
    setScanEnabled(enabled)
    setScanToggling(true)
    try {
      await api.diaries.patch(diary.id, { scan_enabled: enabled })
    } catch (e: unknown) {
      // Revert on failure
      setScanEnabled(!enabled)
      setError(limitMessage(e, diary.plan) ?? (e instanceof Error ? e.message : 'Failed to update scan setting'))
    } finally {
      setScanToggling(false)
    }
  }

  if (authLoading || loading) return <div className="loading">Loading…</div>
  if (!user || !diary) return null

  if (diary.role === 'viewer' || diary.role === 'editor') {
    // A viewer isn't sent the settings, and an editor can't save them. An editor's own special
    // days are here (row 140): Profile and the card on the diary's page lead to them.
    return (
      <>
        <AppHeader back={{ href: `/diaries/${diaryId}`, label: '← Diary' }} />
        <div className="page-container">
          <h1 className="page-title">Diary settings</h1>
          {diary.role === 'editor' && <ChildsDays diaryId={diaryId} />}
          <p>Only the diary owner can change {diary.role === 'editor' ? 'the other' : 'these'} settings.</p>
        </div>
      </>
    )
  }

  const initialValues: Partial<DiaryFormValues> = {
    name: diary.name,
    subject_relation: diary.subject_relation ?? null,
    subject_name: diary.subject_name,
    birth_date: diary.birth_date ?? null,
    tone_hint: diary.tone_hint,
    voice_override: diary.voice_override,
    scan_interval_minutes: diary.scan_interval_minutes,
    timezone: diary.timezone,
    location_name: diary.location_name,
  }

  return (
    <>
      <AppHeader back={{ href: `/diaries/${diaryId}`, label: '← Diary' }} />

      <div className="page-container">
        <div className="page-header">
          <h1 className="page-title">Diary settings</h1>
        </div>

        {error && (
          <div className="error-message" style={{ marginBottom: '1rem' }}>{error}</div>
        )}

        {/* Scan-enabled toggle — edit-only, not in shared DiaryForm */}
        <div className="card" style={{ marginBottom: '1rem' }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <div>
              <div style={{ fontWeight: 600 }}>Auto-scan</div>
              <div style={{ fontSize: '0.85rem', color: 'var(--text-muted)', marginTop: '0.15rem' }}>
                Automatically scan for new calendar events and generate draft entries.
              </div>
            </div>
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', cursor: 'pointer' }}>
              <input
                type="checkbox"
                aria-label="Scan enabled"
                checked={scanEnabled}
                disabled={scanToggling}
                onChange={(e) => handleScanToggle(e.target.checked)}
              />
              <span style={{ fontSize: '0.9rem' }}>{scanEnabled ? 'Enabled' : 'Disabled'}</span>
            </label>
          </div>
        </div>

        <CalendarsCard diaryId={diary.id} scanEnabled={scanEnabled} />

        <div className="card">
          <DiaryForm mode="edit" initialValues={initialValues} saving={saving} showNameRule={nameRuleOn} underBirthDate={<ChildsDays diaryId={diaryId} />} onSave={handleSave} />
        </div>
      </div>
    </>
  )
}

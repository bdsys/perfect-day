'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import AppHeader from '@/components/AppHeader'
import { useParams, useRouter } from 'next/navigation'
import { RuleSuggestions } from '@/components/RuleSuggestions'
import { api, ApiError, type OwnerPlan, type Rule } from '@/lib/api'
import { limitMessage, readOnlyBanner } from '@/lib/plan'
import { useAuth } from '@/lib/auth-context'

// The rule's origin, as a badge beside its name; nothing for the owner's own.
const SOURCE_LABELS: Partial<Record<Rule['source'], string>> = {
  auto_name: 'Auto-created',
  auto_learned: 'Auto-created',
  ai: 'AI-suggested',
}

// What happens to its entries (row 169); nothing for the usual "ask me".
const SHARING_LABELS: Partial<Record<Rule['sharing'], string>> = { draft: 'Keeps drafts', auto: 'Shares automatically' }

export default function RulesListPage() {
  const { diaryId } = useParams<{ diaryId: string }>()
  const { user, loading: authLoading } = useAuth()
  const router = useRouter()

  const [rules, setRules] = useState<Rule[]>([])
  // Null until known, and when loading the diary fails.
  const [diaryHasName, setDiaryHasName] = useState<boolean | null>(null)
  const [plan, setPlan] = useState<OwnerPlan | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notOwner, setNotOwner] = useState(false)
  const [toggling, setToggling] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [applying, setApplying] = useState<string | null>(null)
  const [applyDays, setApplyDays] = useState<Record<string, number>>({})
  const [applySuccess, setApplySuccess] = useState<string | null>(null)

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [user, authLoading, router])

  useEffect(() => {
    if (!user || !diaryId) return
    api.diaries.get(diaryId)
      .then((d) => {
        setDiaryHasName(!!d.subject_name?.trim())
        setPlan(d.plan ?? null)
      })
      .catch(() => setDiaryHasName(null))
    api.rules.list(diaryId)
      .then(setRules)
      .catch((e: unknown) => {
        // Rules run over the owner's calendar, so they are the owner's (S-14).
        if (e instanceof ApiError && e.status === 403) setNotOwner(true)
        else setError(e instanceof Error ? e.message : 'Failed to load rules')
      })
      .finally(() => setLoading(false))
  }, [user, diaryId])

  async function handleToggle(rule: Rule) {
    setToggling(rule.id)
    try {
      const updated = await api.rules.patch(rule.id, { enabled: !rule.enabled })
      setRules(prev => prev.map(r => r.id === rule.id ? updated : r))
    } catch (e: unknown) {
      setError(limitMessage(e) ?? (e instanceof Error ? e.message : 'Failed to update rule'))
    } finally {
      setToggling(null)
    }
  }

  async function handleDelete(rule: Rule) {
    if (!confirm(`Delete rule "${rule.name}"? This cannot be undone.`)) return
    setDeleting(rule.id)
    try {
      await api.rules.delete(rule.id)
      setRules(prev => prev.filter(r => r.id !== rule.id))
    } catch (e: unknown) {
      setError(limitMessage(e) ?? (e instanceof Error ? e.message : 'Failed to delete rule'))
    } finally {
      setDeleting(null)
    }
  }

  async function handleApply(rule: Rule) {
    const days = applyDays[rule.id] ?? 30
    setApplying(rule.id)
    setApplySuccess(null)
    try {
      await api.rules.apply(rule.id, days)
      setApplySuccess(rule.id)
      setTimeout(() => setApplySuccess(null), 4000)
    } catch (e: unknown) {
      if (e instanceof ApiError && e.code === 'rule_disabled') {
        // Turned off elsewhere (another tab, a phone): show it off, with the reason.
        setRules(prev => prev.map(r => r.id === rule.id ? { ...r, enabled: false } : r))
        return
      }
      setError(limitMessage(e) ?? (e instanceof Error ? e.message : 'Failed to apply rule'))
    } finally {
      setApplying(null)
    }
  }

  if (authLoading || loading) return <div className="loading">Loading…</div>
  if (!user) return null

  if (notOwner) {
    return (
      <>
        <AppHeader back={{ href: `/diaries/${diaryId}`, label: '← Diary' }} />
        <div className="container" style={{ paddingTop: '1.5rem', maxWidth: 720 }}>
          <h1 className="page-title">Auto-Creation Rules</h1>
          <p>Only the diary owner can set up auto-creation rules.</p>
        </div>
      </>
    )
  }

  // Adding a name makes the name rule, unless there is another kind of rule (services/name_rule.py).
  const nameHint = diaryHasName === false && rules.every((r) => r.source === 'auto_learned') && (
    <p style={{ marginBottom: '1rem' }}>Add a name in <Link href={`/diaries/${diaryId}/settings`}>settings</Link>, and events that mention it become drafts by themselves.</p>
  )

  return (
    <>
      <AppHeader back={{ href: `/diaries/${diaryId}`, label: '← Diary' }} />
      <div className="container" style={{ paddingTop: '1.5rem', maxWidth: 720 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '1.5rem' }}>
          <h1 className="page-title" style={{ margin: 0 }}>Auto-Creation Rules</h1>
          <button className="btn btn-primary" onClick={() => router.push(`/diaries/${diaryId}/rules/new`)}>
            + New Rule
          </button>
        </div>

        <p style={{ color: 'var(--text-muted)', marginBottom: '1.5rem', fontSize: '0.9rem' }}>
          Rules automatically create diary entries when matching calendar events are synced. Each rule is evaluated against new events at scan time.
        </p>

        {error && <p className="error-message" style={{ marginBottom: '1rem' }}>{error}</p>}

        <RuleSuggestions
          diaryId={diaryId}
          readOnlyReason={plan?.read_only ? readOnlyBanner(plan.plan_name) : null}
          aiDraftsLimit={plan?.ai_drafts_limit ?? null}
          onAdded={(rule) => setRules((prev) => [...prev.filter((r) => r.id !== rule.id), rule])}
        />

        {rules.length === 0 ? (
          <div className="empty-state">
            <p>No rules yet. <Link href={`/diaries/${diaryId}/rules/new`}>Create your first rule</Link> to automatically capture events that match your criteria.</p>
            {nameHint}
          </div>
        ) : (
          <div>
            {nameHint}
            {rules.map(rule => (
              <div key={rule.id} className="card" style={{ marginBottom: '1rem' }}>
                <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: '1rem', flexWrap: 'wrap' }}>
                  <div style={{ flex: '1 1 14rem', minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem 0.75rem', flexWrap: 'wrap' }}>
                      <span style={{ fontWeight: 600, fontSize: '1rem', overflowWrap: 'anywhere' }}>{rule.name}</span>
                      {SOURCE_LABELS[rule.source] && (
                        <span style={{
                          fontSize: '0.75rem',
                          padding: '0.2rem 0.5rem',
                          borderRadius: 4,
                          background: 'var(--bg)',
                          border: '1px solid var(--border)',
                          color: 'var(--text-muted)',
                          fontWeight: 500,
                          whiteSpace: 'nowrap',
                        }}>
                          {SOURCE_LABELS[rule.source]}
                        </span>
                      )}
                      <span style={{
                        fontSize: '0.75rem',
                        padding: '0.2rem 0.5rem',
                        borderRadius: 4,
                        background: rule.enabled ? 'var(--published-bg)' : 'var(--neutral-bg)',
                        color: rule.enabled ? 'var(--published-text)' : 'var(--text-muted)',
                        fontWeight: 500,
                        whiteSpace: 'nowrap',
                      }}>
                        {rule.enabled ? 'Active' : 'Disabled'}
                      </span>
                      {SHARING_LABELS[rule.sharing] && (
                        <span className={`status-badge ${rule.sharing === 'auto' && rule.enabled ? 'status-sharing' : 'status-plain'}`}>
                          {SHARING_LABELS[rule.sharing]}
                        </span>
                      )}
                    </div>
                    {rule.last_applied_at && (
                      <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginTop: '0.25rem' }}>
                        Last applied: {new Date(rule.last_applied_at).toLocaleDateString()}
                      </div>
                    )}
                  </div>
                  <div style={{ display: 'flex', gap: '0.5rem', flexShrink: 0 }}>
                    <button
                      className="btn btn-secondary"
                      style={{ fontSize: '0.8rem', padding: '0.3rem 0.6rem' }}
                      onClick={() => handleToggle(rule)}
                      disabled={toggling === rule.id}
                    >
                      {toggling === rule.id ? '…' : rule.enabled ? 'Disable' : 'Enable'}
                    </button>
                    <button
                      className="btn btn-secondary"
                      style={{ fontSize: '0.8rem', padding: '0.3rem 0.6rem' }}
                      onClick={() => router.push(`/rules/${rule.id}`)}
                    >
                      Edit
                    </button>
                    <button
                      className="btn btn-danger"
                      style={{ fontSize: '0.8rem', padding: '0.3rem 0.6rem' }}
                      onClick={() => handleDelete(rule)}
                      disabled={deleting === rule.id}
                    >
                      {deleting === rule.id ? 'Deleting…' : 'Delete'}
                    </button>
                  </div>
                </div>

                {/* Apply to past N days */}
                <div style={{ marginTop: '0.75rem', display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem', borderTop: '1px solid var(--border)', paddingTop: '0.75rem' }}>
                  <span style={{ fontSize: '0.85rem', color: 'var(--text-muted)' }}>Apply to past</span>
                  <select
                    value={applyDays[rule.id] ?? 30}
                    onChange={(e) => setApplyDays(prev => ({ ...prev, [rule.id]: Number(e.target.value) }))}
                    style={{ fontSize: '0.85rem', padding: '0.2rem 0.4rem' }}
                    disabled={!rule.enabled}
                    aria-describedby={rule.enabled ? undefined : `apply-off-${rule.id}`}
                  >
                    <option value={7}>7 days</option>
                    <option value={30}>30 days</option>
                    <option value={90}>90 days</option>
                  </select>
                  <button
                    className="btn btn-secondary"
                    style={{ fontSize: '0.8rem', padding: '0.3rem 0.6rem' }}
                    onClick={() => handleApply(rule)}
                    disabled={!rule.enabled || applying === rule.id}
                    aria-describedby={rule.enabled ? undefined : `apply-off-${rule.id}`}
                  >
                    {applying === rule.id ? 'Queuing…' : 'Apply'}
                  </button>
                  {!rule.enabled && (
                    <span id={`apply-off-${rule.id}`} style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                      Turn this rule on to use it on past days.
                    </span>
                  )}
                  {applySuccess === rule.id && (
                    <span style={{ fontSize: '0.8rem', color: 'var(--published-text)' }}>Queued ✓</span>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  )
}

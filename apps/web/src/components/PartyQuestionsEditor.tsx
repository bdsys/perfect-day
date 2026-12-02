'use client'

import { useState } from 'react'
import { api, type Party, type PartyQuestion } from '@/lib/api'
import { partyErrorMessage } from '@/lib/partyErrors'

const KIND_LABEL: Record<PartyQuestion['kind'], string> = { one: 'Pick one', many: 'Pick any', text: 'Short answer' }
const MAX_PROMPT = 200
const MAX_CHOICE = 100
const MAX_CHOICES = 10

interface Row {
  id?: string
  label: string
}
interface Draft {
  /** Set while editing an existing question; its kind can't change. */
  editing: PartyQuestion | null
  prompt: string
  kind: PartyQuestion['kind']
  rows: Row[]
}

const plural = (n: number) => `${n} answer${n === 1 ? '' : 's'}`

function draftReady(d: Draft): boolean {
  const prompt = d.prompt.trim()
  if (!prompt || prompt.length > MAX_PROMPT) return false
  if (d.kind === 'text') return true
  const labels = d.rows.map((r) => r.label.trim())
  if (labels.length < 2 || labels.length > MAX_CHOICES) return false
  if (labels.some((l) => !l || l.length > MAX_CHOICE)) return false
  return new Set(labels.map((l) => l.toLowerCase())).size === labels.length
}

/** The parent's questions for guests: add, reword, delete. Hidden on a read-only diary. */
export default function PartyQuestionsEditor({
  party,
  readOnly,
  onChanged,
}: {
  party: Party
  readOnly: boolean
  onChanged: (p: Party) => void
}) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  if (readOnly) return null

  const rsvps = party.rsvps ?? []
  const answersToQuestion = (q: PartyQuestion) =>
    rsvps.filter((r) => r.poll.some((a) => a.question_id === q.id && (a.choice_ids.length > 0 || !!a.text?.trim()))).length
  const answersToChoice = (q: PartyQuestion, choiceId: string) =>
    rsvps.filter((r) => r.poll.some((a) => a.question_id === q.id && a.choice_ids.includes(choiceId))).length

  async function run(action: () => Promise<Party>): Promise<boolean> {
    setError('')
    setBusy(true)
    try {
      onChanged(await action())
      return true
    } catch (e: unknown) {
      setError(partyErrorMessage(e))
      return false
    } finally {
      setBusy(false)
    }
  }

  const startAdd = () => setDraft({ editing: null, prompt: '', kind: 'one', rows: [{ label: '' }, { label: '' }] })
  const startEdit = (q: PartyQuestion) =>
    setDraft({ editing: q, prompt: q.prompt, kind: q.kind, rows: q.choices.map((c) => ({ id: c.id, label: c.label })) })

  const remove = async (q: PartyQuestion) => {
    const n = answersToQuestion(q)
    if (!confirm(n > 0 ? `Delete “${q.prompt}”? Its ${plural(n)} ${n === 1 ? 'is' : 'are'} deleted too.` : `Delete “${q.prompt}”?`)) return
    await run(async () => {
      await api.parties.deleteQuestion(q.id)
      return api.parties.get(party.id)
    })
  }

  const save = async () => {
    if (!draft || !draftReady(draft)) return
    const prompt = draft.prompt.trim()
    const rows = draft.rows.map((r) => ({ ...r, label: r.label.trim() }))
    let ok: boolean
    if (draft.editing) {
      const q = draft.editing
      const kept = new Set(rows.map((r) => r.id))
      const lost = q.choices.filter((c) => !kept.has(c.id)).reduce((n, c) => n + answersToChoice(q, c.id), 0)
      if (lost > 0 && !confirm(`Removing a choice deletes the ${plural(lost)} given to it. Save anyway?`)) return
      const body =
        q.kind === 'text'
          ? { prompt }
          : { prompt, choices: rows.map((r) => (r.id ? { id: r.id, label: r.label } : { label: r.label })) }
      ok = await run(() => api.parties.updateQuestion(q.id, body))
    } else {
      const choices = draft.kind === 'text' ? [] : rows.map((r) => r.label)
      ok = await run(() => api.parties.addQuestion(party.id, { prompt, kind: draft.kind, choices }))
    }
    if (ok) setDraft(null)
  }

  const setRow = (i: number, label: string) =>
    setDraft((d) => d && { ...d, rows: d.rows.map((r, j) => (j === i ? { ...r, label } : r)) })

  return (
    <section style={{ marginBottom: '1.5rem' }}>
      <h2>Questions for guests</h2>
      {error && <p className="error-message" role="alert">{error}</p>}
      <ul>
        {party.questions.map((q) => (
          <li key={q.id}>
            {`${q.prompt} (${KIND_LABEL[q.kind]}${q.choices.length ? `: ${q.choices.map((c) => c.label).join(', ')}` : ''}) `}
            <button type="button" className="btn btn-secondary" aria-label={`Edit ${q.prompt}`} onClick={() => startEdit(q)} disabled={busy}>
              Edit
            </button>{' '}
            <button type="button" className="btn btn-secondary" aria-label={`Delete ${q.prompt}`} onClick={() => remove(q)} disabled={busy}>
              Delete
            </button>
          </li>
        ))}
      </ul>

      {draft ? (
        <form
          aria-label="Question form"
          onSubmit={(ev) => {
            ev.preventDefault()
            void save()
          }}
        >
          <label>
            Question
            <input type="text" value={draft.prompt} maxLength={MAX_PROMPT} onChange={(e) => setDraft({ ...draft, prompt: e.target.value })} />
          </label>
          {!draft.editing && (
            <label>
              Kind
              <select value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value as PartyQuestion['kind'] })}>
                {(Object.keys(KIND_LABEL) as PartyQuestion['kind'][]).map((k) => (
                  <option key={k} value={k}>{KIND_LABEL[k]}</option>
                ))}
              </select>
            </label>
          )}
          {draft.kind !== 'text' && (
            <>
              {draft.rows.map((r, i) => (
                <div key={i} style={{ display: 'flex', gap: '0.5rem' }}>
                  <label>
                    {`Choice ${i + 1}`}
                    <input type="text" value={r.label} maxLength={MAX_CHOICE} onChange={(e) => setRow(i, e.target.value)} />
                  </label>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    aria-label={`Remove choice ${i + 1}`}
                    onClick={() => setDraft({ ...draft, rows: draft.rows.filter((_, j) => j !== i) })}
                  >
                    Remove
                  </button>
                </div>
              ))}
              <button
                type="button"
                className="btn btn-secondary"
                disabled={draft.rows.length >= MAX_CHOICES}
                onClick={() => setDraft({ ...draft, rows: [...draft.rows, { label: '' }] })}
              >
                Add a choice
              </button>
            </>
          )}
          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.5rem' }}>
            <button type="submit" className="btn btn-primary" disabled={busy || !draftReady(draft)}>Save question</button>
            <button type="button" className="btn btn-secondary" onClick={() => setDraft(null)} disabled={busy}>Cancel</button>
          </div>
        </form>
      ) : (
        <button type="button" className="btn btn-secondary" onClick={startAdd} disabled={busy}>Add a question</button>
      )}
    </section>
  )
}

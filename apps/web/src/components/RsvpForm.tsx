'use client'

import { useState } from 'react'
import type { PartyQuestion, PollAnswer, RsvpAnswer, RsvpIn } from '@/lib/api'
import PollFields from './PollFields'

interface Props {
  /** The answer already given, if any. */
  initial: RsvpIn | null
  /** The public page asks for a name; a signed-in member never does. */
  askName: boolean
  /** Who sees the food note: the owner's name, or null when they have none. */
  seenBy: string | null
  /** The parent's questions; shown only to someone coming. */
  questions: PartyQuestion[]
  busy: boolean
  onSubmit: (body: RsvpIn) => void
  onDelete?: () => void
}

const ANSWERS: { value: RsvpAnswer; label: string }[] = [
  { value: 'yes', label: 'Yes' },
  { value: 'no', label: 'No' },
  { value: 'maybe', label: 'Maybe' },
]

/** Only answers that say something, and only for questions still asked. */
function filled(questions: PartyQuestion[], poll: PollAnswer[]): PollAnswer[] {
  const out: PollAnswer[] = []
  for (const q of questions) {
    const a = poll.find((x) => x.question_id === q.id)
    if (!a) continue
    if (q.kind === 'text') {
      const text = (a.text ?? '').trim()
      if (text) out.push({ question_id: q.id, choice_ids: [], text })
    } else {
      const ids = a.choice_ids.filter((id) => q.choices.some((c) => c.id === id))
      if (ids.length) out.push({ question_id: q.id, choice_ids: ids, text: null })
    }
  }
  return out
}

const clamp = (v: string) => Math.min(20, Math.max(0, Math.floor(Number(v)) || 0))

/** A guest's answer: Yes / No / Maybe, how many are coming and a food note. Knows nothing of the API. */
export default function RsvpForm({ initial, askName, seenBy, questions, busy, onSubmit, onDelete }: Props) {
  const [name, setName] = useState('')
  const [answer, setAnswer] = useState<RsvpAnswer | null>(initial?.answer ?? null)
  const [adults, setAdults] = useState(initial ? initial.adults : 1)
  const [children, setChildren] = useState(initial ? initial.children : 0)
  const [foodNote, setFoodNote] = useState(initial?.food_note ?? '')
  const [poll, setPoll] = useState<PollAnswer[]>(initial?.poll ?? [])

  const coming = answer === 'yes' || answer === 'maybe'
  const valid =
    answer !== null && (answer !== 'yes' || adults + children >= 1) && (!askName || name.trim() !== '')

  function submit(ev: React.FormEvent) {
    ev.preventDefault()
    if (!answer || !valid) return
    const body: RsvpIn = coming
      ? { answer, adults, children, food_note: foodNote.trim(), poll: filled(questions, poll) }
      : { answer, adults: 0, children: 0, food_note: '', poll: [] }
    onSubmit(askName ? { ...body, name: name.trim() } : body)
  }

  return (
    <form onSubmit={submit} aria-label="Your answer" style={{ marginBottom: '1.5rem' }}>
      {askName && (
        <label>
          Your name
          <input type="text" required maxLength={60} value={name} onChange={(e) => setName(e.target.value)} />
        </label>
      )}
      <div role="radiogroup" aria-label="Are you coming?" style={{ display: 'flex', gap: '1rem', margin: '0.5rem 0' }}>
        {ANSWERS.map((a) => (
          <label key={a.value} style={{ display: 'flex', gap: '0.25rem', alignItems: 'center' }}>
            <input type="radio" name="answer" checked={answer === a.value} onChange={() => setAnswer(a.value)} />
            {a.label}
          </label>
        ))}
      </div>
      {coming && (
        <>
          <label>
            Adults
            <input type="number" min={0} max={20} value={adults} onChange={(e) => setAdults(clamp(e.target.value))} />
          </label>
          <label>
            Children
            <input type="number" min={0} max={20} value={children} onChange={(e) => setChildren(clamp(e.target.value))} />
          </label>
          <label>
            Food notes (allergies, anything to know)
            <textarea maxLength={500} rows={2} value={foodNote} onChange={(e) => setFoodNote(e.target.value)} />
          </label>
          <p style={{ marginTop: 0 }}>
            {seenBy
              ? `Only ${seenBy} and the people helping with this invitation will see this. It's deleted 30 days after the party.`
              : "Only the family hosting this party will see this. It's deleted 30 days after the party."}
          </p>
          {questions.length > 0 && (
            <>
              <PollFields questions={questions} value={poll} onChange={setPoll} />
              <p style={{ marginTop: 0 }}>
                {seenBy
                  ? `Only ${seenBy} and the people helping with this invitation will see your answers.`
                  : 'Only the family hosting this party will see your answers.'}
              </p>
            </>
          )}
        </>
      )}
      <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
        <button type="submit" className="btn btn-primary" disabled={busy || !valid}>
          Save my answer
        </button>
        {onDelete && initial && (
          <button type="button" className="btn btn-secondary" onClick={onDelete} disabled={busy}>
            Delete my answer
          </button>
        )}
      </div>
    </form>
  )
}

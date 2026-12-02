'use client'

import type { PartyQuestion, PollAnswer } from '@/lib/api'

interface Props {
  questions: PartyQuestion[]
  value: PollAnswer[]
  onChange: (v: PollAnswer[]) => void
}

const MAX_TEXT = 500

/** The invitation's questions as form controls. Knows nothing of the API; answers are blank until touched. */
export default function PollFields({ questions, value, onChange }: Props) {
  const answerFor = (q: PartyQuestion): PollAnswer =>
    value.find((a) => a.question_id === q.id) ?? { question_id: q.id, choice_ids: [], text: null }

  function set(next: PollAnswer) {
    const rest = value.filter((a) => a.question_id !== next.question_id)
    onChange([...rest, next])
  }

  return (
    <>
      {questions.map((q) => {
        const a = answerFor(q)
        if (q.kind === 'text') {
          return (
            <label key={q.id} style={{ display: 'block' }}>
              {q.prompt}
              <textarea
                maxLength={MAX_TEXT}
                rows={2}
                value={a.text ?? ''}
                onChange={(e) => set({ ...a, text: e.target.value })}
              />
            </label>
          )
        }
        const many = q.kind === 'many'
        return (
          <div
            key={q.id}
            role={many ? 'group' : 'radiogroup'}
            aria-label={q.prompt}
            style={{ margin: '0.5rem 0' }}
          >
            <div>{q.prompt}</div>
            {q.choices.map((c) => {
              const on = a.choice_ids.includes(c.id)
              return (
                <label key={c.id} style={{ display: 'flex', gap: '0.25rem', alignItems: 'center' }}>
                  <input
                    type={many ? 'checkbox' : 'radio'}
                    name={`q-${q.id}`}
                    checked={on}
                    onChange={() =>
                      set({
                        ...a,
                        choice_ids: many ? (on ? a.choice_ids.filter((id) => id !== c.id) : [...a.choice_ids, c.id]) : [c.id],
                      })
                    }
                  />
                  {c.label}
                </label>
              )
            })}
            {!many && a.choice_ids.length > 0 && (
              <button type="button" className="btn btn-secondary" onClick={() => set({ ...a, choice_ids: [] })}>
                Clear
              </button>
            )}
          </div>
        )
      })}
    </>
  )
}

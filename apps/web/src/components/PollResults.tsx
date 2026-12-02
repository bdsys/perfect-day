import type { PartyQuestion, Rsvp } from '@/lib/api'

/** What each guest answered to each question, for the parent. Names follow the Answers table's order. */
export default function PollResults({ questions, rsvps }: { questions: PartyQuestion[]; rsvps: Rsvp[] }) {
  if (questions.length === 0) return null
  const answerOf = (r: Rsvp, questionId: string) => r.poll.find((a) => a.question_id === questionId)

  return (
    <section style={{ marginBottom: '1.5rem' }}>
      <h2>Questions</h2>
      {questions.map((q) => (
        <div key={q.id} style={{ marginBottom: '1rem' }}>
          <h3>{q.prompt}</h3>
          {q.kind === 'text' ? (
            <ul>
              {rsvps.flatMap((r) => {
                const text = answerOf(r, q.id)?.text
                return text ? [<li key={r.id}>{`${r.name}: ${text}`}</li>] : []
              })}
            </ul>
          ) : (
            <ul>
              {q.choices.map((c) => {
                const names = rsvps.filter((r) => answerOf(r, q.id)?.choice_ids.includes(c.id)).map((r) => r.name)
                return <li key={c.id}>{names.length ? `${c.label} · ${names.length}: ${names.join(', ')}` : `${c.label} · 0`}</li>
              })}
            </ul>
          )}
        </div>
      ))}
    </section>
  )
}

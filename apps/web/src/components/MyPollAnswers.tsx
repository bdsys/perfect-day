import type { PartyQuestion, PollAnswer } from '@/lib/api'

/** A guest's own saved answers, one line per answered question. Answers to removed questions or choices are skipped. */
export default function MyPollAnswers({ questions, poll }: { questions: PartyQuestion[]; poll: PollAnswer[] }) {
  const lines = questions.flatMap((q) => {
    const a = poll.find((p) => p.question_id === q.id)
    if (!a) return []
    const said =
      q.kind === 'text'
        ? (a.text ?? '').trim()
        : q.choices.filter((c) => a.choice_ids.includes(c.id)).map((c) => c.label).join(', ')
    return said ? [{ id: q.id, text: `${q.prompt}: ${said}` }] : []
  })
  if (lines.length === 0) return null
  return (
    <ul>
      {lines.map((l) => (
        <li key={l.id}>{l.text}</li>
      ))}
    </ul>
  )
}

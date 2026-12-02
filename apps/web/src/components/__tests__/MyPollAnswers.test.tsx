import { render, screen } from '@testing-library/react'
import MyPollAnswers from '../MyPollAnswers'
import type { PartyQuestion } from '@/lib/api'

const questions: PartyQuestion[] = [
  { id: 'q1', prompt: 'Pizza or pasta?', kind: 'one', choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Pasta' }] },
  { id: 'q2', prompt: 'Which days?', kind: 'many', choices: [{ id: 'd1', label: 'Sat' }, { id: 'd2', label: 'Sun' }, { id: 'd3', label: 'Mon' }] },
  { id: 'q3', prompt: 'Anything else?', kind: 'text', choices: [] },
]
const lines = () => screen.queryAllByRole('listitem').map((li) => li.textContent)

describe('MyPollAnswers', () => {
  it('lists each answer in question order, picks in choice order', () => {
    render(
      <MyPollAnswers
        questions={questions}
        poll={[
          { question_id: 'q3', choice_ids: [], text: 'We bring chairs' },
          { question_id: 'q2', choice_ids: ['d3', 'd1'], text: null },
          { question_id: 'q1', choice_ids: ['c2'], text: null },
        ]}
      />,
    )
    expect(lines()).toEqual(['Pizza or pasta?: Pasta', 'Which days?: Sat, Mon', 'Anything else?: We bring chairs'])
  })

  it('skips unanswered questions and choices or questions that are gone', () => {
    render(
      <MyPollAnswers
        questions={questions}
        poll={[
          { question_id: 'gone', choice_ids: ['c1'], text: null },
          { question_id: 'q1', choice_ids: ['stale'], text: null },
          { question_id: 'q2', choice_ids: ['stale', 'd2'], text: null },
          { question_id: 'q3', choice_ids: [], text: '   ' },
        ]}
      />,
    )
    expect(lines()).toEqual(['Which days?: Sun'])
  })

  it('renders nothing when there is nothing to show', () => {
    const { container } = render(<MyPollAnswers questions={questions} poll={[]} />)
    expect(container).toBeEmptyDOMElement()
  })
})

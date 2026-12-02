import { render, screen } from '@testing-library/react'
import PollResults from '../PollResults'
import type { PartyQuestion, Rsvp } from '@/lib/api'

const pick: PartyQuestion = {
  id: 'q1', prompt: 'Which food?', kind: 'many',
  choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Cake' }],
}
const text: PartyQuestion = { id: 'q2', prompt: 'Allergies?', kind: 'text', choices: [] }
const rsvp = (id: string, name: string, poll: Rsvp['poll']): Rsvp => ({
  id, name, signed_in: false, answer: 'yes', adults: 1, children: 0, food_note: '', poll, updated_at: '2026-03-01T00:00:00Z',
})

describe('PollResults', () => {
  it('lists choices with counts and names', () => {
    render(
      <PollResults
        questions={[pick]}
        rsvps={[
          rsvp('r1', "Sam's mum", [{ question_id: 'q1', choice_ids: ['c1'], text: null }]),
          rsvp('r2', 'Grandma', [{ question_id: 'q1', choice_ids: ['c1', 'c2'], text: null }]),
        ]}
      />,
    )
    expect(screen.getByRole('heading', { name: 'Questions' })).toBeInTheDocument()
    expect(screen.getByText('Which food?')).toBeInTheDocument()
    expect(screen.getByText("Pizza · 2: Sam's mum, Grandma")).toBeInTheDocument()
    expect(screen.getByText('Cake · 1: Grandma')).toBeInTheDocument()
  })

  it('shows a choice nobody picked as label · 0', () => {
    render(<PollResults questions={[pick]} rsvps={[rsvp('r1', 'Sam', [{ question_id: 'q1', choice_ids: ['c1'], text: null }])]} />)
    expect(screen.getByText('Cake · 0')).toBeInTheDocument()
  })

  it('lists text answers with names', () => {
    render(
      <PollResults
        questions={[text]}
        rsvps={[
          rsvp('r1', 'Sam', [{ question_id: 'q2', choice_ids: [], text: 'Peanuts' }]),
          rsvp('r2', 'Gran', []),
        ]}
      />,
    )
    expect(screen.getByText('Sam: Peanuts')).toBeInTheDocument()
    expect(screen.queryByText(/Gran/)).not.toBeInTheDocument()
  })

  it('renders nothing without questions', () => {
    const { container } = render(<PollResults questions={[]} rsvps={[]} />)
    expect(container).toBeEmptyDOMElement()
  })
})

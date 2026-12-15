import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import PartyQuestionsEditor from '../PartyQuestionsEditor'
import { api, ApiError, type Party, type PartyQuestion, type Rsvp } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: { parties: { addQuestion: jest.fn(), updateQuestion: jest.fn(), deleteQuestion: jest.fn(), get: jest.fn() } },
  }
})

const food: PartyQuestion = {
  id: 'q1', prompt: 'Which food?', kind: 'one',
  choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Cake' }],
}
const rsvp = (id: string, poll: Rsvp['poll']): Rsvp => ({
  id, name: id, signed_in: false, answer: 'yes', adults: 1, children: 0, food_note: '', poll, updated_at: '2026-03-01T00:00:00Z',
})
const party = (over: Partial<Party> = {}): Party => ({
  id: 'party-1', diary_id: 'd', title: 'Pool party', party_date: '2026-03-14', start_time: '14:00:00', end_time: null,
  place: null, address: null, note: null, rsvp_by: null, no_gifts: false, status: 'published', cancelled: false, rsvp_open: true,
  coming: 0, wish_list: null, my_rsvp: null, questions: [], rsvps: [], link: null, shared_by: 'Andrew', ...over,
})
const answered = (): Rsvp[] => [
  rsvp('r1', [{ question_id: 'q1', choice_ids: ['c1'], text: null }]),
  rsvp('r2', [{ question_id: 'q1', choice_ids: ['c1'], text: null }]),
  rsvp('r3', [{ question_id: 'q1', choice_ids: ['c2'], text: null }]),
]

let confirmSpy: jest.SpyInstance
beforeEach(() => {
  jest.resetAllMocks()
  confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(true)
})
afterEach(() => confirmSpy.mockRestore())

describe('PartyQuestionsEditor', () => {
  it('adds a pick-one question with two choices', async () => {
    const saved = party({ questions: [food] })
    ;(api.parties.addQuestion as jest.Mock).mockResolvedValue(saved)
    const onChanged = jest.fn()
    render(<PartyQuestionsEditor party={party()} readOnly={false} onChanged={onChanged} />)
    expect(screen.getByRole('heading', { name: 'Questions for guests' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add a question' }))
    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'Which food?' } })
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'one' } })
    fireEvent.change(screen.getByLabelText('Choice 1'), { target: { value: 'Pizza' } })
    fireEvent.change(screen.getByLabelText('Choice 2'), { target: { value: 'Cake' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save question' }))
    await waitFor(() =>
      expect(api.parties.addQuestion).toHaveBeenCalledWith('party-1', { prompt: 'Which food?', kind: 'one', choices: ['Pizza', 'Cake'] }),
    )
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(saved))
  })

  it('blocks saving a pick question with fewer than 2 choices', () => {
    render(<PartyQuestionsEditor party={party()} readOnly={false} onChanged={jest.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Add a question' }))
    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'Which food?' } })
    fireEvent.change(screen.getByLabelText('Choice 1'), { target: { value: 'Pizza' } })
    expect(screen.getByRole('button', { name: 'Save question' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Choice 2'), { target: { value: 'Cake' } })
    expect(screen.getByRole('button', { name: 'Save question' })).toBeEnabled()
    fireEvent.change(screen.getByLabelText('Choice 2'), { target: { value: 'pizza' } })
    expect(screen.getByRole('button', { name: 'Save question' })).toBeDisabled()
  })

  it('reword keeps choice ids in the PATCH body', async () => {
    ;(api.parties.updateQuestion as jest.Mock).mockResolvedValue(party({ questions: [food] }))
    render(<PartyQuestionsEditor party={party({ questions: [food] })} readOnly={false} onChanged={jest.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit Which food?' }))
    expect(screen.queryByLabelText('Kind')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'What to eat?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add a choice' }))
    fireEvent.change(screen.getByLabelText('Choice 3'), { target: { value: 'Fruit' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save question' }))
    await waitFor(() =>
      expect(api.parties.updateQuestion).toHaveBeenCalledWith('q1', {
        prompt: 'What to eat?',
        choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Cake' }, { label: 'Fruit' }],
      }),
    )
    expect(confirmSpy).not.toHaveBeenCalled()
  })

  it('asks before deleting an answered question, with the count', async () => {
    ;(api.parties.deleteQuestion as jest.Mock).mockResolvedValue(undefined)
    const fresh = party()
    ;(api.parties.get as jest.Mock).mockResolvedValue(fresh)
    const onChanged = jest.fn()
    render(<PartyQuestionsEditor party={party({ questions: [food], rsvps: answered() })} readOnly={false} onChanged={onChanged} />)
    fireEvent.click(screen.getByRole('button', { name: 'Delete Which food?' }))
    expect(confirmSpy).toHaveBeenCalledWith('Delete “Which food?”? Its 3 answers are deleted too.')
    await waitFor(() => expect(api.parties.deleteQuestion).toHaveBeenCalledWith('q1'))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(fresh))
    expect(api.parties.get).toHaveBeenCalledWith('party-1')
  })

  it('says "is deleted" for a single answer', () => {
    confirmSpy.mockReturnValue(false)
    render(<PartyQuestionsEditor party={party({ questions: [food], rsvps: answered().slice(0, 1) })} readOnly={false} onChanged={jest.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Delete Which food?' }))
    expect(confirmSpy).toHaveBeenCalledWith('Delete “Which food?”? Its 1 answer is deleted too.')
  })

  it('does not delete when the parent says no', () => {
    confirmSpy.mockReturnValue(false)
    render(<PartyQuestionsEditor party={party({ questions: [food], rsvps: answered() })} readOnly={false} onChanged={jest.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Delete Which food?' }))
    expect(api.parties.deleteQuestion).not.toHaveBeenCalled()
  })

  it('asks before removing an answered choice', async () => {
    ;(api.parties.updateQuestion as jest.Mock).mockResolvedValue(party({ questions: [food] }))
    render(<PartyQuestionsEditor party={party({ questions: [food], rsvps: answered() })} readOnly={false} onChanged={jest.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit Which food?' }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove choice 1' }))
    fireEvent.change(screen.getByLabelText('Choice 1'), { target: { value: 'Cake' } })
    // Choice 1 is now the old "Cake" row (c2); removing "Pizza" (c1) held 2 answers.
    fireEvent.click(screen.getByRole('button', { name: 'Add a choice' }))
    fireEvent.change(screen.getByLabelText('Choice 2'), { target: { value: 'Fruit' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save question' }))
    expect(confirmSpy).toHaveBeenCalledWith('Removing a choice deletes the 2 answers given to it. Save anyway?')
    await waitFor(() =>
      expect(api.parties.updateQuestion).toHaveBeenCalledWith('q1', {
        prompt: 'Which food?',
        choices: [{ id: 'c2', label: 'Cake' }, { label: 'Fruit' }],
      }),
    )
  })

  it('deletes an unanswered question without the count line', async () => {
    ;(api.parties.deleteQuestion as jest.Mock).mockResolvedValue(undefined)
    ;(api.parties.get as jest.Mock).mockResolvedValue(party())
    render(<PartyQuestionsEditor party={party({ questions: [food], rsvps: [rsvp('r1', [])] })} readOnly={false} onChanged={jest.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Delete Which food?' }))
    expect(confirmSpy).toHaveBeenCalledWith('Delete “Which food?”?')
    await waitFor(() => expect(api.parties.deleteQuestion).toHaveBeenCalledWith('q1'))
  })

  it('shows the 10-question message on too_many_questions', async () => {
    ;(api.parties.addQuestion as jest.Mock).mockRejectedValue(new ApiError(409, 'x', 'too_many_questions'))
    render(<PartyQuestionsEditor party={party()} readOnly={false} onChanged={jest.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Add a question' }))
    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'Stay to help?' } })
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'text' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save question' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('An invitation can have up to 10 questions.')
  })

  it('hidden on a read-only diary', () => {
    const { container } = render(<PartyQuestionsEditor party={party({ questions: [food] })} readOnly onChanged={jest.fn()} />)
    expect(container).toBeEmptyDOMElement()
  })
})

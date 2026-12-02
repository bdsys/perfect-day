import { render, screen, fireEvent } from '@testing-library/react'
import RsvpForm from '../RsvpForm'
import type { PartyQuestion } from '@/lib/api'

const QUESTIONS: PartyQuestion[] = [
  { id: 'q1', prompt: 'Pizza or pasta?', kind: 'one', choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Pasta' }] },
  { id: 'q2', prompt: 'Can you help?', kind: 'many', choices: [{ id: 'c3', label: 'Set up' }, { id: 'c4', label: 'Clean up' }] },
  { id: 'q3', prompt: 'Anything else?', kind: 'text', choices: [] },
]

function setup(over: Partial<React.ComponentProps<typeof RsvpForm>> = {}) {
  const props = {
    initial: null,
    askName: false,
    seenBy: 'Andrew' as string | null,
    questions: [] as PartyQuestion[],
    busy: false,
    onSubmit: jest.fn(),
    ...over,
  }
  render(<RsvpForm {...props} />)
  return props
}

const pick = (label: string) => fireEvent.click(screen.getByRole('radio', { name: label }))
const save = () => screen.getByRole('button', { name: 'Save my answer' })

describe('RsvpForm', () => {
  it('Save waits for an answer; Yes with 0 people is disabled', () => {
    setup()
    expect(save()).toBeDisabled()
    pick('Yes')
    expect(save()).toBeEnabled()
    fireEvent.change(screen.getByLabelText('Adults'), { target: { value: '0' } })
    fireEvent.change(screen.getByLabelText('Children'), { target: { value: '0' } })
    expect(save()).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Children'), { target: { value: '2' } })
    expect(save()).toBeEnabled()
  })

  it('hides the name field unless askName, and then needs a name', () => {
    const { unmount } = render(
      <RsvpForm initial={null} askName={false} seenBy={null} questions={[]} busy={false} onSubmit={jest.fn()} />,
    )
    expect(screen.queryByLabelText('Your name')).not.toBeInTheDocument()
    unmount()
    setup({ askName: true })
    pick('Yes')
    expect(save()).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: ' Gran ' } })
    expect(save()).toBeEnabled()
  })

  it('sends the answer without a name when not asked for one', () => {
    const props = setup()
    pick('Yes')
    fireEvent.change(screen.getByLabelText('Adults'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Children'), { target: { value: '1' } })
    fireEvent.change(screen.getByLabelText(/Food notes/), { target: { value: ' nut allergy ' } })
    fireEvent.click(save())
    expect(props.onSubmit).toHaveBeenCalledWith({ answer: 'yes', adults: 2, children: 1, food_note: 'nut allergy', poll: [] })
  })

  it('sends the trimmed name when asked, and zero people for No', () => {
    const props = setup({ askName: true })
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: ' Gran ' } })
    pick('No')
    expect(screen.queryByLabelText('Adults')).not.toBeInTheDocument()
    fireEvent.click(save())
    expect(props.onSubmit).toHaveBeenCalledWith({ answer: 'no', adults: 0, children: 0, food_note: '', poll: [], name: 'Gran' })
  })

  it('says who sees the food note', () => {
    const { unmount } = render(
      <RsvpForm initial={null} askName={false} seenBy="Andrew" questions={[]} busy={false} onSubmit={jest.fn()} />,
    )
    pick('Maybe')
    expect(
      screen.getByText("Only Andrew and the people helping with this invitation will see this. It's deleted 30 days after the party."),
    ).toBeInTheDocument()
    unmount()
    render(<RsvpForm initial={null} askName={false} seenBy={null} questions={[]} busy={false} onSubmit={jest.fn()} />)
    pick('Maybe')
    expect(
      screen.getByText("Only the family hosting this party will see this. It's deleted 30 days after the party."),
    ).toBeInTheDocument()
  })

  it('starts from the earlier answer and offers to delete it', () => {
    const onDelete = jest.fn()
    setup({ initial: { answer: 'maybe', adults: 1, children: 3, food_note: 'veg' }, onDelete })
    expect(screen.getByRole('radio', { name: 'Maybe' })).toBeChecked()
    expect(screen.getByLabelText('Children')).toHaveValue(3)
    fireEvent.click(screen.getByRole('button', { name: 'Delete my answer' }))
    expect(onDelete).toHaveBeenCalled()
  })

  it('has no delete button without an earlier answer', () => {
    setup({ onDelete: jest.fn() })
    expect(screen.queryByRole('button', { name: 'Delete my answer' })).not.toBeInTheDocument()
  })

  describe('questions', () => {
    const typeText = (v: string) => fireEvent.change(screen.getByLabelText('Anything else?'), { target: { value: v } })

    it('shows questions only for yes and maybe', () => {
      setup({ questions: QUESTIONS })
      expect(screen.queryByText('Pizza or pasta?')).not.toBeInTheDocument()
      pick('Yes')
      expect(screen.getByText('Pizza or pasta?')).toBeInTheDocument()
      pick('No')
      expect(screen.queryByText('Pizza or pasta?')).not.toBeInTheDocument()
      pick('Maybe')
      expect(screen.getByText('Pizza or pasta?')).toBeInTheDocument()
    })

    it('shows nothing extra when there are no questions', () => {
      setup()
      pick('Yes')
      expect(screen.queryByText(/will see your answers/)).not.toBeInTheDocument()
    })

    it('submits poll for yes and an empty poll for no', () => {
      const props = setup({ questions: QUESTIONS })
      pick('Yes')
      fireEvent.click(screen.getByRole('radio', { name: 'Pasta' }))
      fireEvent.click(screen.getByRole('checkbox', { name: 'Clean up' }))
      typeText(' Gluten free ')
      fireEvent.click(save())
      expect(props.onSubmit).toHaveBeenLastCalledWith(
        expect.objectContaining({
          poll: [
            { question_id: 'q1', choice_ids: ['c2'], text: null },
            { question_id: 'q2', choice_ids: ['c4'], text: null },
            { question_id: 'q3', choice_ids: [], text: 'Gluten free' },
          ],
        }),
      )
      pick('No')
      fireEvent.click(save())
      expect(props.onSubmit).toHaveBeenLastCalledWith(expect.objectContaining({ answer: 'no', poll: [] }))
    })

    it('drops blank answers', () => {
      const props = setup({ questions: QUESTIONS })
      pick('Yes')
      fireEvent.click(screen.getByRole('radio', { name: 'Pizza' }))
      fireEvent.click(screen.getByRole('button', { name: 'Clear' }))
      typeText('   ')
      fireEvent.click(save())
      expect(props.onSubmit).toHaveBeenCalledWith(expect.objectContaining({ poll: [] }))
    })

    it('drops answers to choices that are no longer offered', () => {
      const props = setup({
        questions: QUESTIONS.slice(0, 1),
        initial: {
          answer: 'yes', adults: 1, children: 0, food_note: '',
          poll: [{ question_id: 'q1', choice_ids: ['gone'], text: null }, { question_id: 'zz', choice_ids: [], text: 'old' }],
        },
      })
      fireEvent.click(save())
      expect(props.onSubmit).toHaveBeenCalledWith(expect.objectContaining({ poll: [] }))
    })

    it('prefills poll from initial', () => {
      setup({
        questions: QUESTIONS,
        initial: {
          answer: 'yes', adults: 1, children: 0, food_note: '',
          poll: [
            { question_id: 'q1', choice_ids: ['c1'], text: null },
            { question_id: 'q2', choice_ids: ['c3', 'c4'], text: null },
            { question_id: 'q3', choice_ids: [], text: 'Hello' },
          ],
        },
      })
      expect(screen.getByRole('radio', { name: 'Pizza' })).toBeChecked()
      expect(screen.getByRole('checkbox', { name: 'Set up' })).toBeChecked()
      expect(screen.getByRole('checkbox', { name: 'Clean up' })).toBeChecked()
      expect(screen.getByLabelText('Anything else?')).toHaveValue('Hello')
    })

    it("shows the answers note with the owner's name", () => {
      const { unmount } = render(
        <RsvpForm initial={null} askName={false} seenBy="Andrew" questions={QUESTIONS} busy={false} onSubmit={jest.fn()} />,
      )
      pick('Yes')
      expect(screen.getByText('Only Andrew and the people helping with this invitation will see your answers.')).toBeInTheDocument()
      unmount()
      render(<RsvpForm initial={null} askName={false} seenBy={null} questions={QUESTIONS} busy={false} onSubmit={jest.fn()} />)
      pick('Yes')
      expect(screen.getByText('Only the family hosting this party will see your answers.')).toBeInTheDocument()
    })
  })
})

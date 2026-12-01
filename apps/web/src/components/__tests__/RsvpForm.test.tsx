import { render, screen, fireEvent } from '@testing-library/react'
import RsvpForm from '../RsvpForm'

function setup(over: Partial<React.ComponentProps<typeof RsvpForm>> = {}) {
  const props = {
    initial: null,
    askName: false,
    seenBy: 'Andrew' as string | null,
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
      <RsvpForm initial={null} askName={false} seenBy={null} busy={false} onSubmit={jest.fn()} />,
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
    expect(props.onSubmit).toHaveBeenCalledWith({ answer: 'yes', adults: 2, children: 1, food_note: 'nut allergy' })
  })

  it('sends the trimmed name when asked, and zero people for No', () => {
    const props = setup({ askName: true })
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: ' Gran ' } })
    pick('No')
    expect(screen.queryByLabelText('Adults')).not.toBeInTheDocument()
    fireEvent.click(save())
    expect(props.onSubmit).toHaveBeenCalledWith({ answer: 'no', adults: 0, children: 0, food_note: '', name: 'Gran' })
  })

  it('says who sees the food note', () => {
    const { unmount } = render(
      <RsvpForm initial={null} askName={false} seenBy="Andrew" busy={false} onSubmit={jest.fn()} />,
    )
    pick('Maybe')
    expect(
      screen.getByText("Only Andrew and the people helping with this invitation will see this. It's deleted 30 days after the party."),
    ).toBeInTheDocument()
    unmount()
    render(<RsvpForm initial={null} askName={false} seenBy={null} busy={false} onSubmit={jest.fn()} />)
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
})

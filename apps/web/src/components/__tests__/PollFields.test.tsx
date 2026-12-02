import { useState } from 'react'
import { render, screen, fireEvent } from '@testing-library/react'
import PollFields from '../PollFields'
import type { PartyQuestion, PollAnswer } from '@/lib/api'

const QUESTIONS: PartyQuestion[] = [
  { id: 'q1', prompt: 'Pizza or pasta?', kind: 'one', choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Pasta' }] },
  { id: 'q2', prompt: 'Can you help?', kind: 'many', choices: [{ id: 'c3', label: 'Set up' }, { id: 'c4', label: 'Clean up' }] },
  { id: 'q3', prompt: 'Anything else?', kind: 'text', choices: [] },
]

function Harness({ onChange }: { onChange?: (v: PollAnswer[]) => void }) {
  const [value, setValue] = useState<PollAnswer[]>([])
  return (
    <PollFields
      questions={QUESTIONS}
      value={value}
      onChange={(v) => {
        setValue(v)
        onChange?.(v)
      }}
    />
  )
}

describe('PollFields', () => {
  it('renders each kind with its prompt as the label', () => {
    render(<Harness />)
    expect(screen.getByRole('radiogroup', { name: 'Pizza or pasta?' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Pizza' })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Can you help?' })).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'Set up' })).toBeInTheDocument()
    expect(screen.getByLabelText('Anything else?')).toBeInstanceOf(HTMLTextAreaElement)
  })

  it('one allows a single choice and Clear empties it', () => {
    render(<Harness />)
    expect(screen.queryByRole('button', { name: 'Clear' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: 'Pizza' }))
    fireEvent.click(screen.getByRole('radio', { name: 'Pasta' }))
    expect(screen.getByRole('radio', { name: 'Pasta' })).toBeChecked()
    expect(screen.getByRole('radio', { name: 'Pizza' })).not.toBeChecked()
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }))
    expect(screen.getByRole('radio', { name: 'Pasta' })).not.toBeChecked()
    expect(screen.queryByRole('button', { name: 'Clear' })).not.toBeInTheDocument()
  })

  it('many toggles choices', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Set up' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Clean up' }))
    expect(screen.getByRole('checkbox', { name: 'Set up' })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Clean up' })).toBeChecked()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Set up' }))
    expect(screen.getByRole('checkbox', { name: 'Set up' })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Clean up' })).toBeChecked()
  })

  it('text is capped at 500', () => {
    const onChange = jest.fn()
    render(<Harness onChange={onChange} />)
    const box = screen.getByLabelText('Anything else?')
    expect(box).toHaveAttribute('maxlength', '500')
    expect(box).toHaveAttribute('rows', '2')
    fireEvent.change(box, { target: { value: 'hi' } })
    expect(onChange).toHaveBeenLastCalledWith([{ question_id: 'q3', choice_ids: [], text: 'hi' }])
  })
})

import { render, screen, fireEvent } from '@testing-library/react'
import { RuleForm } from '../RuleForm'
import { type RuleCondition } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { rules: { preview: jest.fn().mockResolvedValue(null) } } }
})

it('offers "contains the word" next to "contains"', () => {
  render(<RuleForm diaryId="d1" saving={false} onSave={jest.fn()} />)
  const labels = screen.getAllByRole('option').map((o) => o.textContent)
  const i = labels.indexOf('contains')
  expect(labels[i + 1]).toBe('contains the word')
})

it('saves "contains the word" as the op contains_word, with no case_sensitive', () => {
  const onSave = jest.fn()
  render(<RuleForm diaryId="d1" saving={false} onSave={onSave} />)
  fireEvent.change(screen.getByPlaceholderText('e.g. Soccer practices'), { target: { value: 'Emma' } })
  fireEvent.change(screen.getByDisplayValue('contains'), { target: { value: 'contains_word' } })
  fireEvent.change(screen.getByPlaceholderText('value'), { target: { value: 'Emma' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save Rule' }))
  const condition = onSave.mock.calls[0][1]
  expect(JSON.stringify(condition)).toContain('"op":"contains_word"')
  expect(JSON.stringify(condition)).not.toContain('case_sensitive')
})

it('does not send case_sensitive from an old rule that holds it', () => {
  const onSave = jest.fn()
  const old = {
    op: 'AND',
    children: [{ field: 'title', op: 'contains', value: 'soccer', case_sensitive: false }],
  } as unknown as RuleCondition
  render(<RuleForm diaryId="d1" initialName="Soccer" initialCondition={old} saving={false} onSave={onSave} />)
  fireEvent.click(screen.getByRole('button', { name: 'Save Rule' }))
  expect(JSON.stringify(onSave.mock.calls[0][1])).not.toContain('case_sensitive')
})

describe('what happens to its entries (row 169)', () => {
  const radio = (name: RegExp) => screen.getByRole('radio', { name })

  it('asks unless told otherwise, and says that nobody checks the story', () => {
    const onSave = jest.fn()
    render(<RuleForm diaryId="d1" initialName="Soccer" saving={false} onSave={onSave} />)
    expect(screen.getByRole('group', { name: 'When an entry from this rule is ready' })).toBeInTheDocument()
    expect(radio(/^Ask me to share/)).toBeChecked()
    expect(radio(/^Share automatically/)).toHaveAccessibleName(
      'Share automatically 24 hours after a photo is added, unless you stop it. Nobody checks that the story is true. Read it when you add the photo.',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Save Rule' }))
    expect(onSave.mock.calls[0][3]).toBe('ask')
  })

  it.each([[/^Keep as draft/, 'draft'], [/^Share automatically/, 'auto']] as const)('saves %s', (name, value) => {
    const onSave = jest.fn()
    render(<RuleForm diaryId="d1" initialName="Soccer" saving={false} onSave={onSave} />)
    fireEvent.click(radio(name))
    fireEvent.click(screen.getByRole('button', { name: 'Save Rule' }))
    expect(onSave.mock.calls[0][3]).toBe(value)
  })

  it('shows what the rule has now', () => {
    render(<RuleForm diaryId="d1" initialSharing="auto" saving={false} onSave={jest.fn()} />)
    expect(radio(/^Share automatically/)).toBeChecked()
  })
})

import { render, screen, fireEvent } from '@testing-library/react'
import { DiaryForm, DiaryFormValues } from '../DiaryForm'

const noop = () => {}

const defaultSave = jest.fn()

beforeEach(() => {
  defaultSave.mockClear()
})

describe('DiaryForm — basics', () => {
  it('renders the Name field', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={noop} />)
    expect(screen.getByLabelText('Name')).toBeInTheDocument()
  })

  it('renders "Who is this diary about?" relation buttons', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={noop} />)
    expect(screen.getByRole('button', { name: /myself/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /my child/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /my family/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /someone else/i })).toBeInTheDocument()
  })

  it('renders the Their name field', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={noop} />)
    expect(screen.getByLabelText(/their name/i)).toBeInTheDocument()
  })

  it('renders the Tone field with default value', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={noop} />)
    const tone = screen.getByLabelText(/tone/i)
    expect(tone).toBeInTheDocument()
    expect((tone as HTMLInputElement).value).toBe('warm, narrative')
  })
})

describe('DiaryForm — relation button selection', () => {
  it('marks a relation button as selected when clicked', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={noop} />)
    const child = screen.getByRole('button', { name: /my child/i })
    fireEvent.click(child)
    expect(child.className).toMatch(/btn-primary/)
  })

  it('deselects the previously selected relation when another is clicked', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={noop} />)
    const myself = screen.getByRole('button', { name: /myself/i })
    const child = screen.getByRole('button', { name: /my child/i })
    fireEvent.click(myself)
    fireEvent.click(child)
    expect(myself.className).not.toMatch(/btn-primary/)
    expect(child.className).toMatch(/btn-primary/)
  })
})

describe('DiaryForm — Advanced section', () => {
  it('advanced section is collapsed by default', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={noop} />)
    expect(screen.queryByLabelText(/narrative voice/i)).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/scan frequency/i)).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/timezone/i)).not.toBeInTheDocument()
  })

  it('reveals voice, scan frequency and timezone when Advanced is toggled', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={noop} />)
    fireEvent.click(screen.getByText(/advanced/i))
    expect(screen.getByLabelText(/narrative voice/i)).toBeInTheDocument()
    expect(screen.getByLabelText(/scan frequency/i)).toBeInTheDocument()
    expect(screen.getByLabelText(/timezone/i)).toBeInTheDocument()
  })
})

describe('DiaryForm — onSave callback', () => {
  it('calls onSave with the entered values when submitted', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={defaultSave} />)

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: "Emma's diary" } })
    fireEvent.click(screen.getByRole('button', { name: /my child/i }))
    fireEvent.change(screen.getByLabelText(/their name/i), { target: { value: 'Emma' } })

    fireEvent.click(screen.getByRole('button', { name: /create diary/i }))

    expect(defaultSave).toHaveBeenCalledTimes(1)
    const values: DiaryFormValues = defaultSave.mock.calls[0][0]
    expect(values.name).toBe("Emma's diary")
    expect(values.subject_relation).toBe('child')
    expect(values.subject_name).toBe('Emma')
    expect(values.tone_hint).toBe('warm, narrative')
    expect(values.voice_override).toBeNull()
  })

  it('defaults subject_relation to "self" when no relation button is selected', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={defaultSave} />)

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'My diary' } })
    fireEvent.click(screen.getByRole('button', { name: /create diary/i }))

    expect(defaultSave).toHaveBeenCalledTimes(1)
    const values: DiaryFormValues = defaultSave.mock.calls[0][0]
    expect(values.subject_relation).toBe('self')
  })

  it('does not call onSave when name is empty', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={defaultSave} />)
    fireEvent.click(screen.getByRole('button', { name: /create diary/i }))
    expect(defaultSave).not.toHaveBeenCalled()
  })

  it('disables the save button while saving', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={true} onSave={noop} />)
    expect(screen.getByRole('button', { name: /saving/i })).toBeDisabled()
  })
})

describe('DiaryForm — edit mode pre-fill', () => {
  it('pre-fills all fields from initialValues in edit mode', () => {
    const initial: Partial<DiaryFormValues> = {
      name: 'Test diary',
      subject_relation: 'child',
      subject_name: 'Leo',
      tone_hint: 'playful',
      voice_override: 'second',
      scan_interval_minutes: 120,
      timezone: 'America/New_York',
    }
    render(<DiaryForm showNameRule={false} mode="edit" initialValues={initial} saving={false} onSave={noop} />)

    expect((screen.getByLabelText('Name') as HTMLInputElement).value).toBe('Test diary')
    expect((screen.getByLabelText(/their name/i) as HTMLInputElement).value).toBe('Leo')
    expect((screen.getByLabelText(/tone/i) as HTMLInputElement).value).toBe('playful')
    // My Child button should be highlighted
    expect(screen.getByRole('button', { name: /my child/i }).className).toMatch(/btn-primary/)

    // Advanced section should show pre-filled values
    fireEvent.click(screen.getByText(/advanced/i))
    expect((screen.getByLabelText(/narrative voice/i) as HTMLSelectElement).value).toBe('second')
    expect((screen.getByLabelText(/scan frequency/i) as HTMLSelectElement).value).toBe('120')
    expect((screen.getByLabelText(/timezone/i) as HTMLInputElement).value).toBe('America/New_York')
  })

  it('shows "Save changes" button text in edit mode', () => {
    render(<DiaryForm showNameRule={false} mode="edit" saving={false} onSave={noop} initialValues={{ name: 'Test' }} />)
    expect(screen.getByRole('button', { name: /save changes/i })).toBeInTheDocument()
  })

  it('shows "Create diary" button text in create mode', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={noop} />)
    expect(screen.getByRole('button', { name: /create diary/i })).toBeInTheDocument()
  })
})

const typeName = (value: string) =>
  fireEvent.change(screen.getByLabelText(/their name/i), { target: { value } })

describe('DiaryForm — name rule switch (create)', () => {
  const text = (word: string) =>
    `When a calendar event mentions "${word}", we'll start a draft for you. You can change this on the rules page.`
  const offText = (word: string) =>
    `We won't start drafts when a calendar event mentions "${word}". You can change this on the rules page.`
  const LABEL = 'Start drafts from my calendar'
  const theSwitch = () => screen.getByRole('switch', { name: LABEL })
  const noSwitch = () => {
    expect(screen.queryByRole('switch')).toBeNull()
    expect(screen.queryByText(/mentions/)).toBeNull()
  }
  const form = (props = {}) => (
    <DiaryForm mode="create" saving={false} onSave={defaultSave} showNameRule {...props} />
  )
  function save(): DiaryFormValues {
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'D' } })
    fireEvent.click(screen.getByRole('button', { name: /create diary/i }))
    return defaultSave.mock.calls[defaultSave.mock.calls.length - 1][0]
  }

  it('is on by default and follows the name as it is typed', () => {
    render(form())
    noSwitch()
    typeName('Emma Rose')
    expect(theSwitch()).toBeChecked()
    expect(screen.getByText(text('Emma'))).toBeInTheDocument()
    typeName('Zoe')
    expect(screen.getByText(text('Zoe'))).toBeInTheDocument()
  })

  it('uses the whole name for a family and counts no relation as self', () => {
    render(form())
    typeName('The  Lasses')
    expect(screen.getByText(text('The'))).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /my family/i }))
    expect(screen.getByText(text('The Lasses'))).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /my child/i }))
    expect(screen.getByText(text('The'))).toBeInTheDocument()
  })

  it('the text describes the switch and the name field', () => {
    render(form())
    const field = screen.getByLabelText(/their name/i)
    expect(field).not.toHaveAttribute('aria-describedby')
    typeName('Emma')
    expect(theSwitch()).toHaveAccessibleDescription(text('Emma'))
    expect(field).toHaveAccessibleDescription(text('Emma'))
    typeName('J')
    expect(field).not.toHaveAttribute('aria-describedby')
  })

  it('sends on, and off after a tap on its label', () => {
    render(form())
    typeName('Emma')
    expect(save().name_rule_enabled).toBe(true)
    fireEvent.click(screen.getByText(LABEL))
    expect(theSwitch()).not.toBeChecked()
    expect(screen.getByText(offText('Emma'))).toBeInTheDocument()
    expect(theSwitch()).toHaveAccessibleDescription(offText('Emma'))
    expect(screen.getByLabelText(/their name/i)).toHaveAccessibleDescription(offText('Emma'))
    expect(save().name_rule_enabled).toBe(false)
    fireEvent.click(theSwitch())
    expect(screen.getByText(text('Emma'))).toBeInTheDocument()
  })

  it('stays off when the name is changed, or cleared and typed again', () => {
    render(form())
    typeName('Emma')
    fireEvent.click(theSwitch())
    typeName('Zoe')
    expect(theSwitch()).not.toBeChecked()
    expect(screen.getByText(offText('Zoe'))).toBeInTheDocument()
    typeName('')
    noSwitch()
    typeName('Emma')
    expect(theSwitch()).not.toBeChecked()
    expect(save().name_rule_enabled).toBe(false)
  })

  it('stays off through a save', () => {
    const { rerender } = render(form())
    typeName('Emma')
    fireEvent.click(theSwitch())
    rerender(form({ saving: true }))
    rerender(form())
    expect(theSwitch()).not.toBeChecked()
  })

  it.each(['', 'J', '!!'])('is absent, and nothing is sent, with the name "%s"', (name) => {
    render(form())
    typeName('Emma')
    fireEvent.click(theSwitch())
    typeName(name)
    noSwitch()
    expect(save()).not.toHaveProperty('name_rule_enabled')
  })
})

describe('DiaryForm — name rule text (edit)', () => {
  const text = (word: string) =>
    `When a calendar event mentions "${word}", we'll start a draft for you. You can change this on the rules page.`
  const form = (showNameRule: boolean) => (
    <DiaryForm mode="edit" saving={false} onSave={defaultSave} showNameRule={showNameRule}
      initialValues={{ name: 'D', subject_name: 'Emma' }} />
  )

  it('says what the rule does, with no switch, and sends nothing about it', () => {
    render(form(true))
    expect(screen.getByText(text('Emma'))).toBeInTheDocument()
    expect(screen.getByLabelText(/their name/i)).toHaveAccessibleDescription(text('Emma'))
    expect(screen.queryByRole('switch')).toBeNull()
    typeName('Zoe Kim')
    expect(screen.getByText(text('Zoe'))).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }))
    expect(defaultSave.mock.calls[0][0]).not.toHaveProperty('name_rule_enabled')
  })

  it('is absent when showNameRule is false', () => {
    render(form(false))
    expect(screen.queryByText(/mentions/)).toBeNull()
  })
})

describe('DiaryForm — birth date', () => {
  const field = () => screen.queryByLabelText(/their birth date/i)
  const child = { name: 'D', subject_relation: 'child' }

  it('is asked only for a child, and says what it is for', () => {
    render(<DiaryForm showNameRule={false} mode="create" saving={false} onSave={noop} />)
    expect(field()).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /my child/i }))
    expect(field()).toHaveAccessibleDescription(
      'Shows how old they were on each entry, to everyone who can see it. The AI never gets it.',
    )
    fireEvent.click(screen.getByRole('button', { name: /someone else/i }))
    expect(field()).toBeNull()
  })

  it('can be skipped', () => {
    render(<DiaryForm showNameRule={false} mode="create" initialValues={child} saving={false} onSave={defaultSave} />)
    fireEvent.click(screen.getByRole('button', { name: 'Create diary' }))
    expect(defaultSave.mock.calls[0][0].birth_date).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('is saved, shown again, and removed when cleared', () => {
    render(
      <DiaryForm showNameRule={false} mode="edit" initialValues={{ ...child, birth_date: '2023-03-14' }} saving={false} onSave={defaultSave} />,
    )
    expect(field()).toHaveValue('2023-03-14')
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    fireEvent.change(field()!, { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(defaultSave.mock.calls.map(([v]) => v.birth_date)).toEqual(['2023-03-14', null])
  })

  it('is not sent once the diary is about someone else', () => {
    render(
      <DiaryForm showNameRule={false} mode="edit" initialValues={{ ...child, birth_date: '2023-03-14' }} saving={false} onSave={defaultSave} />,
    )
    fireEvent.click(screen.getByRole('button', { name: /my family/i }))
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(defaultSave.mock.calls[0][0].birth_date).toBeNull()
  })

  it.each([
    ['9999-01-01', /can’t be after today/],
    ['0203-03-14', /too long ago/],
  ])('refuses %s without saving, until it is changed', (value, message) => {
    render(<DiaryForm showNameRule={false} mode="create" initialValues={child} saving={false} onSave={defaultSave} />)
    fireEvent.change(field()!, { target: { value } })
    fireEvent.click(screen.getByRole('button', { name: 'Create diary' }))
    expect(screen.getByRole('alert')).toHaveTextContent(message)
    expect(field()).toHaveFocus()
    expect(defaultSave).not.toHaveBeenCalled()
    fireEvent.change(field()!, { target: { value: '2023-03-14' } })
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a half-typed date is not taken for an empty one', () => {
    render(<DiaryForm showNameRule={false} mode="create" initialValues={child} saving={false} onSave={defaultSave} />)
    Object.defineProperty(field()!, 'validity', { value: { badInput: true } })
    fireEvent.click(screen.getByRole('button', { name: 'Create diary' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Finish the birth date, or clear it.')
    expect(defaultSave).not.toHaveBeenCalled()
  })
})

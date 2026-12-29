import { useState } from 'react'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { MentionBox } from '@/components/MentionBox'
import { api, type Person } from '@/lib/api'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { entries: { taggable: jest.fn() } },
}))

const taggable = api.entries.taggable as jest.Mock
const person = (name: string): Person => ({ id: `p-${name}`, name, avatar: { kind: 'initial' } })
const [kate, kay] = [person('Kate'), person('Kay')]
const onPick = jest.fn()
const ask = () => api.entries.taggable('e1')

function Page() {
  const [text, setText] = useState('')
  return <MentionBox id="body" label="Tag a friend" people={ask} value={text} onChange={setText} onPick={onPick} aria-label="Body" />
}
const box = () => screen.getByRole('textbox', { name: 'Body' }) as HTMLTextAreaElement
async function type(text: string) {
  await act(async () => { fireEvent.change(box(), { target: { value: text, selectionStart: text.length } }) })
}

beforeEach(() => {
  jest.resetAllMocks()
  taggable.mockResolvedValue([kate, kay, person('Sam')])
})

it('asks for friends only once an @ is typed, and once', async () => {
  render(<Page />)
  await type('A castle')
  expect(taggable).not.toHaveBeenCalled()
  await type('A castle with @k')
  await type('A castle with @ka')
  expect(taggable).toHaveBeenCalledTimes(1)
  expect(screen.getByRole('group', { name: 'Tag a friend' })).toBeInTheDocument()
  expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Kate', 'Kay'])
})

it('writes the name without the @, puts the cursor after it and says who was picked', async () => {
  render(<Page />)
  await type('A castle with @kat')
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Kate' })) })
  expect(box()).toHaveValue('A castle with Kate')
  expect(box()).toHaveFocus()
  expect(box().selectionStart).toBe(18)
  expect(onPick).toHaveBeenCalledWith(kate)
  expect(screen.queryByRole('button')).toBeNull()
})

it('never picks on Enter in the text: that is a new line', async () => {
  render(<Page />)
  await type('With @kat')
  expect(fireEvent.keyDown(box(), { key: 'Enter' })).toBe(true)
  expect(onPick).not.toHaveBeenCalled()
})

it('works with the keyboard: down into the list, Escape back out', async () => {
  render(<Page />)
  await type('With @ka')
  fireEvent.keyDown(box(), { key: 'ArrowDown' })
  expect(screen.getByRole('button', { name: 'Kate' })).toHaveFocus()
  fireEvent.keyDown(screen.getByRole('button', { name: 'Kate' }), { key: 'ArrowDown' })
  expect(screen.getByRole('button', { name: 'Kay' })).toHaveFocus()
  fireEvent.keyDown(screen.getByRole('button', { name: 'Kay' }), { key: 'Escape' })
  expect(box()).toHaveFocus()
  expect(screen.queryByRole('button')).toBeNull()
  // Another @ is another question.
  await type('With @ka and @kat')
  expect(screen.getByRole('button', { name: 'Kate' })).toBeInTheDocument()
})

it('is an ordinary text box when friends cannot be loaded', async () => {
  taggable.mockRejectedValue(new Error('offline'))
  render(<Page />)
  await type('With @ka')
  expect(screen.queryByRole('button')).toBeNull()
  expect(box()).toHaveValue('With @ka')
})

it('offers friends again for a new @ in the same place after Escape', async () => {
  render(<Page />)
  await type('@ka')
  fireEvent.keyDown(box(), { key: 'Escape' })
  expect(screen.queryByRole('button')).toBeNull()
  await type('')
  await type('@sa')
  expect(screen.getByRole('button', { name: 'Sam' })).toBeInTheDocument()
})

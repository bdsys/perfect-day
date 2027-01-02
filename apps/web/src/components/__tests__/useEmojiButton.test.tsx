import { act, fireEvent, render, screen } from '@testing-library/react'
import { useRef, useState } from 'react'
import { useEmojiButton } from '@/components/useEmojiButton'

// The real list draws only what fits on screen, and jsdom has no sizes; its CommonJS build, the one
// Jest takes, is broken as well (0.4.0). e2e/emoji.spec.ts uses the real one.
const mockLoad = jest.fn()
jest.mock('frimousse', () => jest.requireActual('../__mocks__/frimousse').fakeFrimousse((...a: unknown[]) => mockLoad(...a)))

function Form({ first = '' }: { first?: string }) {
  const box = useRef<HTMLInputElement>(null)
  const [text, setText] = useState(first)
  const emoji = useEmojiButton(box, text, setText)
  return (
    <>
      <input ref={box} aria-label="Title" value={text} onChange={(e) => setText(e.target.value)} />
      {emoji.button}
      {emoji.list}
    </>
  )
}

const title = () => screen.getByRole<HTMLInputElement>('textbox', { name: 'Title' })
const button = () => screen.getByRole('button', { name: 'Add an emoji' })
const open = async () => { await act(async () => { fireEvent.click(button()) }) }
const pick = () => fireEvent.click(screen.getByRole('button', { name: '🎉' }))
const putCursor = (start: number, end = start) => {
  title().focus()
  title().setSelectionRange(start, end)
}

beforeEach(() => { mockLoad.mockReset().mockResolvedValue({}) })

it('puts the emoji at the cursor, closes, and leaves the cursor after it', async () => {
  render(<Form first="Good day" />)
  putCursor(4)
  await open()
  expect(button()).toHaveAttribute('aria-expanded', 'true')
  pick()
  expect(title()).toHaveValue('Good🎉 day')
  expect(title()).toHaveFocus()
  expect(title().selectionStart).toBe(6)
  expect(title().selectionEnd).toBe(6)
  expect(screen.queryByRole('group', { name: 'Add an emoji' })).toBeNull()
})

it('goes over selected text', async () => {
  render(<Form first="Good day" />)
  putCursor(5, 8)
  await open()
  pick()
  expect(title()).toHaveValue('Good 🎉')
})

it('goes at the end of a box nobody has been in', async () => {
  render(<Form first="Good day" />)
  title().setSelectionRange(0, 0)
  await open()
  pick()
  expect(title()).toHaveValue('Good day🎉')
})

it('a second emoji goes after the first', async () => {
  render(<Form />)
  await open()
  pick()
  await open()
  pick()
  expect(title()).toHaveValue('🎉🎉')
})

it('Escape closes the list and goes back to the button', async () => {
  render(<Form />)
  await open()
  fireEvent.keyDown(screen.getByPlaceholderText('Search emoji'), { key: 'Escape' })
  expect(screen.queryByRole('group', { name: 'Add an emoji' })).toBeNull()
  expect(button()).toHaveFocus()
})

it('reads the list from our own site only', async () => {
  render(<Form />)
  await open()
  expect(mockLoad).toHaveBeenCalledWith('en', expect.objectContaining({ emojibaseUrl: '/emoji' }))
})

it('says so when the list cannot be loaded, and Try again loads it', async () => {
  mockLoad.mockRejectedValueOnce(new Error('offline'))
  jest.spyOn(console, 'error').mockImplementation(() => {})
  render(<Form first="Typed" />)
  await open()
  expect(screen.getByRole('alert')).toHaveTextContent('Emoji could not be loaded.')
  const again = screen.getByRole('button', { name: 'Try again' })
  expect(again).toHaveFocus() // the search box that had it is gone
  await act(async () => { fireEvent.click(again) })
  expect(screen.queryByRole('alert')).toBeNull()
  pick()
  expect(title()).toHaveValue('Typed🎉')
})

it('Escape closes it after a failure too', async () => {
  mockLoad.mockRejectedValueOnce(new Error('offline'))
  render(<Form />)
  await open()
  fireEvent.keyDown(screen.getByRole('button', { name: 'Try again' }), { key: 'Escape' })
  expect(screen.queryByRole('group', { name: 'Add an emoji' })).toBeNull()
  expect(button()).toHaveFocus()
})

it('picking the emoji that is selected already leaves the cursor after it, once', async () => {
  render(<Form first="Hi 🎉 you" />)
  putCursor(3, 5)
  await open()
  pick()
  expect(title()).toHaveFocus()
  expect(title().selectionStart).toBe(5)
  act(() => title().setSelectionRange(9, 9))
  fireEvent.change(title(), { target: { value: 'Hi 🎉 you!' } })
  expect(title().selectionStart).toBe(10)
})

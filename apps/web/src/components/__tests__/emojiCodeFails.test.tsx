import { act, fireEvent, render, screen } from '@testing-library/react'
import { useRef, useState } from 'react'
import { useEmojiButton } from '@/components/useEmojiButton'

// Offline, or a tab left open across a deploy: the code of the list can't be fetched.
let mockOffline = true
jest.mock('@/components/EmojiList', () => {
  if (mockOffline) throw new Error('ChunkLoadError')
  return { __esModule: true, default: () => <p>the list</p> }
})

function Form() {
  const box = useRef<HTMLInputElement>(null)
  const [text, setText] = useState('Half an entry')
  const emoji = useEmojiButton(box, text, setText)
  return <><input ref={box} aria-label="Title" value={text} onChange={(e) => setText(e.target.value)} />{emoji.button}{emoji.list}</>
}

it('keeps the page and what was typed, says so, and Try again fetches it', async () => {
  render(<Form />)
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add an emoji' })) })
  expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('Half an entry')
  expect(screen.getByRole('alert')).toHaveTextContent('Emoji could not be loaded.')
  mockOffline = false
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Try again' })) })
  expect(screen.getByText('the list')).toBeInTheDocument()
})

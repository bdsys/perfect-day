import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { EntryTalk } from '@/components/EntryTalk'
import { api, type Mentionable, type Talk, type TalkComment } from '@/lib/api'

jest.mock('frimousse', () => jest.requireActual('../__mocks__/frimousse').fakeFrimousse(async () => ({})))
jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { talk: { get: jest.fn(), comment: jest.fn(), mentionable: jest.fn() }, auth: { updateProfile: jest.fn() }, people: { avatar: jest.fn() } },
}))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ refreshUser: () => Promise.resolve() }) }))

const talk = api.talk as jest.Mocked<typeof api.talk>
const kate: Mentionable = { id: 'k', name: 'Kate', opens: false }
const loaded: Talk = { diary_name: 'Nora’s Diary', guests: [], reactions: [], comments: [], has_earlier: false, gif_key: 'key' }
const box = () => screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Write a comment' })
const type = async (text: string) => {
  await act(async () => {
    box().focus()
    fireEvent.change(box(), { target: { value: text, selectionStart: text.length } })
  })
}
const click = async (name: string) => { await act(async () => { fireEvent.click(screen.getByRole('button', { name })) }) }
const emojiList = () => screen.queryByRole('group', { name: 'Add an emoji' })
const gifList = () => screen.queryByRole('group', { name: 'Add a GIF' })

beforeEach(async () => {
  jest.resetAllMocks()
  talk.get.mockResolvedValue(loaded)
  talk.mentionable.mockResolvedValue([kate])
  render(<EntryTalk entryId="e1" alwaysOpen />)
  await act(async () => {})
})

it('an emoji goes into the comment, which keeps the person who was picked', async () => {
  await type('Ask @ka')
  await click('Kate')
  box().setSelectionRange(3, 3)
  await click('Add an emoji')
  await click('🎉')
  expect(box()).toHaveValue('Ask🎉 Kate')
  talk.comment.mockResolvedValue({ id: 'c', author: { id: 's', name: 'Sam', avatar: { kind: 'initial' } }, body: 'Ask🎉 Kate', mentions: ['Kate'], gif_slug: null, created_at: new Date().toISOString(), can_delete: false } as TalkComment)
  await click('Send')
  expect(talk.comment).toHaveBeenCalledWith('e1', 'Ask🎉 Kate', [kate])
})

it('one list is open at a time', async () => {
  await click('GIF')
  await click('Add an emoji')
  expect(emojiList()).toBeInTheDocument()
  expect(gifList()).toBeNull()
  await click('GIF')
  expect(gifList()).toBeInTheDocument()
  expect(emojiList()).toBeNull()
})

it('an emoji that makes the comment too long says so, and Send waits', async () => {
  await type('a'.repeat(2000))
  await click('Add an emoji')
  await click('🎉')
  expect(within(document.body).getByRole('alert')).toHaveTextContent('Take out 2.')
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
})

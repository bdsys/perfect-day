import { act, fireEvent, render, screen } from '@testing-library/react'
import { EntryTalk } from '@/components/EntryTalk'
import { api, ApiError, type Mentionable, type Talk, type TalkComment } from '@/lib/api'
import { onShowEntry } from '@/lib/talk'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { talk: { get: jest.fn(), comment: jest.fn(), mentionable: jest.fn() }, auth: { updateProfile: jest.fn() }, people: { avatar: jest.fn() } },
}))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ refreshUser: () => Promise.resolve() }) }))

const talk = api.talk as jest.Mocked<typeof api.talk>
const kate: Mentionable = { id: 'k', name: 'Kate', opens: false }
const eve: Mentionable = { id: 'e', name: 'Eve', opens: true }
const said = (body: string, mentions: string[] = []): TalkComment => ({
  id: `c-${body}`, author: { id: 's', name: 'Sam', avatar: { kind: 'initial' } }, body, mentions, created_at: new Date().toISOString(), can_delete: false,
})
const loaded = (comments: TalkComment[] = []): Talk => ({ diary_name: 'Nora’s Diary', guests: [], reactions: [], comments, has_earlier: false })
const box = () => screen.getByRole('textbox', { name: 'Write a comment' })
const type = async (text: string) => {
  await act(async () => { fireEvent.change(box(), { target: { value: text, selectionStart: text.length } }) })
}
const click = async (name: string | RegExp) => { await act(async () => { fireEvent.click(screen.getByRole('button', { name })) }) }
const show = async (comments: TalkComment[] = []) => {
  talk.get.mockResolvedValue(loaded(comments))
  render(<EntryTalk entryId="e1" alwaysOpen />)
  await act(async () => {})
}

beforeEach(() => {
  jest.resetAllMocks()
  talk.mentionable.mockResolvedValue([kate, eve])
})

it('marks the names that were picked, and only those', async () => {
  await show([said('Kate and Leo dug', ['Kate'])])
  expect(document.querySelectorAll('.tagged-name')).toHaveLength(1)
  expect(screen.getByText('Kate')).toHaveClass('tagged-name')
})

it('picks somebody with @ and sends who it was', async () => {
  await show()
  await type('Ask @ka')
  expect(screen.getByRole('group', { name: 'Mention somebody' })).toBeInTheDocument()
  await click('Kate')
  expect(box()).toHaveValue('Ask Kate')
  expect(screen.queryByText(/can open this entry/)).toBeNull()
  talk.comment.mockResolvedValue(said('Ask Kate', ['Kate']))
  await click('Send')
  expect(talk.comment).toHaveBeenCalledWith('e1', 'Ask Kate', [kate])
  expect(talk.mentionable).toHaveBeenCalledTimes(1)
  // The next comment starts with nobody.
  await type('Kate again')
  talk.comment.mockResolvedValue(said('Kate again'))
  await click('Send')
  expect(talk.comment).toHaveBeenLastCalledWith('e1', 'Kate again', [])
})

it('says before and after the pick that it opens the entry, and shows who is tagged once sent', async () => {
  await show()
  const reloaded = jest.fn()
  const stop = onShowEntry('e1', reloaded)
  await type('With @ev')
  await click('Eve will be able to open this entry')
  expect(screen.getByText('Eve will be tagged, and can open this entry with its photos and comments.')).toBeInTheDocument()
  talk.comment.mockResolvedValue(said('With Eve', ['Eve']))
  await click('Send')
  expect(talk.comment).toHaveBeenCalledWith('e1', 'With Eve', [eve])
  expect(reloaded).toHaveBeenCalled()
  expect(talk.get).toHaveBeenCalledTimes(2) // "Eve, who is tagged, sees the comments too"
  stop()
})

it('deleting the name takes the pick back', async () => {
  await show()
  await type('With @ev')
  await click(/^Eve/)
  await type('With Evelyn')
  expect(screen.queryByText(/can open this entry/)).toBeNull()
  talk.comment.mockResolvedValue(said('With Evelyn'))
  await click('Send')
  expect(talk.comment).toHaveBeenCalledWith('e1', 'With Evelyn', [])
})

it.each([
  ['mentions_changed', 'Who can see this entry has changed, so your comment was not sent. Type @ and pick the names again.'],
  ['too_many_tags', 'An entry can have up to 10 people tagged.'],
])('%s: says why, keeps the words, and asks again whom to offer', async (code, text) => {
  await show()
  await type('With @ev')
  await click(/^Eve/)
  talk.comment.mockRejectedValue(new ApiError(409, code, code))
  await click('Send')
  expect(screen.getByRole('alert')).toHaveTextContent(text)
  expect(box()).toHaveValue('With Eve')
  expect(screen.queryByText(/can open this entry/)).toBeNull()
  await type('With Eve @ka')
  expect(talk.mentionable).toHaveBeenCalledTimes(2)
})

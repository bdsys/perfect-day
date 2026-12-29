import { act, fireEvent, render, screen } from '@testing-library/react'
import { EntryTalk } from '@/components/EntryTalk'
import { api, ApiError, type Mentionable, type Talk, type TalkComment } from '@/lib/api'
import { onShowEntry, onShowTags, showComments } from '@/lib/talk'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { talk: { get: jest.fn(), comment: jest.fn(), deleteComment: jest.fn(), mentionable: jest.fn() }, auth: { updateProfile: jest.fn() }, people: { avatar: jest.fn() } },
}))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ refreshUser: () => Promise.resolve() }) }))

const talk = api.talk as jest.Mocked<typeof api.talk>
const kate: Mentionable = { id: 'k', name: 'Kate', opens: false }
const eve: Mentionable = { id: 'e', name: 'Eve', opens: true }
const said = (body: string, mentions: string[] = []): TalkComment => ({
  id: `c-${body}`, author: { id: 's', name: 'Sam', avatar: { kind: 'initial' } }, body, mentions, gif_slug: null, created_at: new Date().toISOString(), can_delete: false,
})
const loaded = (comments: TalkComment[] = []): Talk => ({ diary_name: 'Nora’s Diary', guests: [], reactions: [], comments, has_earlier: false, gif_key: null })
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

it('an entry with ten people tagged already: the others picked stay picked', async () => {
  await show()
  await type('Ask @ka')
  await click('Kate')
  await type('Ask Kate and @ev')
  await click(/^Eve/)
  talk.comment.mockRejectedValue(new ApiError(409, 'too_many_tags', 'too_many_tags'))
  await click('Send')
  expect(screen.getByRole('alert')).toHaveTextContent('An entry can have up to 10 people tagged.')
  await type('Ask Kate')
  talk.comment.mockResolvedValue(said('Ask Kate', ['Kate']))
  await click('Send')
  expect(talk.comment).toHaveBeenLastCalledWith('e1', 'Ask Kate', [kate])
})

it('somebody taken back stays taken back, whoever else has their name', async () => {
  const outside: Mentionable = { id: 'k2', name: 'Kate', opens: true }
  talk.mentionable.mockResolvedValue([kate, outside, eve])
  await show()
  await type('Ask @ka')
  await click('Kate will be able to open this entry')
  await type('Ask ')
  await type('Ask @ka')
  await click('Kate')
  expect(screen.queryByText(/can open this entry/)).toBeNull()
  talk.comment.mockResolvedValue(said('Ask Kate', ['Kate']))
  await click('Send')
  expect(talk.comment).toHaveBeenLastCalledWith('e1', 'Ask Kate', [kate])
})

it('one name left for two people opens the entry to neither', async () => {
  const outside: Mentionable = { id: 'k2', name: 'Kate', opens: true }
  talk.mentionable.mockResolvedValue([kate, outside])
  await show()
  await type('@ka')
  await click('Kate')
  await type('Kate @ka')
  await click(/^Kate will/)
  expect(screen.getByText(/^Kate will be tagged/)).toBeInTheDocument()
  await type('Kate')
  expect(screen.queryByText(/can open this entry/)).toBeNull()
})

it('a name typed by hand in the next comment picks nobody', async () => {
  await show()
  await type('With @ev')
  await click(/^Eve/)
  await type('hello')
  talk.comment.mockResolvedValue(said('hello'))
  await click('Send')
  await type('Eve was there')
  expect(screen.queryByText(/can open this entry/)).toBeNull()
  await click('Send')
  expect(talk.comment).toHaveBeenLastCalledWith('e1', 'Eve was there', [])
})

it('keeps who is picked while the comment before it is on its way', async () => {
  await show()
  await type('Ask @ka')
  await click('Kate')
  let arrive: (c: TalkComment) => void = () => {}
  talk.comment.mockReturnValue(new Promise((done) => { arrive = done }))
  await click('Send')
  await type('Ask Kate and @ka')
  await click('Kate')
  await act(async () => arrive(said('Ask Kate', ['Kate'])))
  expect(box()).toHaveValue('and Kate')
  talk.comment.mockResolvedValue(said('and Kate', ['Kate']))
  await click('Send')
  expect(talk.comment).toHaveBeenLastCalledWith('e1', 'and Kate', [kate])
})

it('asks again whom to offer once the audience or the tags change', async () => {
  talk.get.mockResolvedValue(loaded())
  const { rerender } = render(<EntryTalk entryId="e1" alwaysOpen justUs tagged="" />)
  await act(async () => {})
  await type('@k')
  rerender(<EntryTalk entryId="e1" alwaysOpen tagged="" />)
  await type('@ka')
  expect(talk.mentionable).toHaveBeenCalledTimes(2)
  rerender(<EntryTalk entryId="e1" alwaysOpen tagged="Kate" />)
  await type('@kat')
  expect(talk.mentionable).toHaveBeenCalledTimes(3)
})

it('says so when it mentions more than ten people', async () => {
  const many = Array.from({ length: 11 }, (_, i): Mentionable => ({ id: `p${i}`, name: `Person${String.fromCharCode(65 + i)}`, opens: false }))
  talk.mentionable.mockResolvedValue(many)
  await show()
  for (const p of many) {
    await type(`${(box() as HTMLTextAreaElement).value} @${p.name}`)
    await click(p.name)
  }
  expect(screen.getByRole('alert')).toHaveTextContent('A comment can mention up to 10 people.')
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
})

it('says so when a picked name makes it too long', async () => {
  await show()
  await type(`${'a'.repeat(1996)} @ka`)
  await click('Kate')
  expect(screen.getByRole('alert')).toHaveTextContent('A comment can be up to 2,000 characters long. Take out 1.')
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
})

describe('deleting a comment that mentions a friend tagged from outside', () => {
  const mine = { ...said('Ask Eve', ['Eve']), can_delete: true }
  const open = async (over: Partial<Talk>, props: { alwaysOpen?: boolean; justUs?: boolean } = { alwaysOpen: true }) => {
    talk.get.mockResolvedValue({ ...loaded([mine]), guests: ['Eve'], can_tag: true, ...over })
    render(<EntryTalk entryId="e1" {...props} />)
    await act(async () => {})
    if (!props.alwaysOpen) await click(/Comment/)
  }
  let confirm: jest.SpyInstance
  beforeEach(() => {
    Element.prototype.scrollIntoView = jest.fn()
    confirm = jest.spyOn(window, 'confirm').mockReturnValue(true)
  })
  const STAYS = 'Eve is still tagged, and can still open this entry.'

  it('says before and after that they can still open it, and leads to where to change that', async () => {
    await open({})
    const shown = jest.fn()
    const stop = onShowTags('e1', shown)
    await click('Delete')
    expect(confirm).toHaveBeenCalledWith(`Delete this comment? This cannot be undone. ${STAYS}`)
    expect(screen.getByText(STAYS)).toBeInTheDocument()
    await click('Change who is tagged')
    expect(shown).toHaveBeenCalled()
    stop()
  })

  it('leads to the entry from the Feed', async () => {
    await open({}, {})
    await click('Delete')
    expect(screen.getByRole('link', { name: 'Change who is tagged' })).toHaveAttribute('href', '/entries/e1#tags')
  })

  it('goes once they are no longer tagged', async () => {
    await open({})
    await click('Delete')
    expect(screen.getByText(STAYS)).toBeInTheDocument()
    talk.get.mockResolvedValue({ ...loaded([]), can_tag: true })
    await act(async () => showComments('e1')) // loads again
    expect(screen.queryByText(STAYS)).toBeNull()
  })

  it.each([
    ['somebody in the diary', { guests: [] }, {}],
    ['a reader, who can change no tags', { can_tag: false }, {}],
    ['an entry that is just for us', {}, { justUs: true }],
  ])('not for %s', async (_, over, props) => {
    await open(over, { alwaysOpen: true, ...props })
    await click('Delete')
    expect(confirm).toHaveBeenCalledWith('Delete this comment? This cannot be undone.')
    expect(screen.queryByText(/still/)).toBeNull()
  })

  it('not when the comment stays', async () => {
    confirm.mockReturnValue(false)
    await open({})
    await click('Delete')
    expect(screen.queryByText(STAYS)).toBeNull()
  })
})

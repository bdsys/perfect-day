/** Row 166: answering a comment, one level deep, and reacting to one. */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { EntryTalk } from '@/components/EntryTalk'
import { api, ApiError, type Talk, type TalkComment } from '@/lib/api'
import { showComments } from '@/lib/talk'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: {
    talk: {
      get: jest.fn(), seen: jest.fn(), comment: jest.fn(), deleteComment: jest.fn(), mentionable: jest.fn(),
      reactToComment: jest.fn(), unreactToComment: jest.fn(),
    },
    auth: { updateProfile: jest.fn() },
    people: { avatar: jest.fn() },
  },
}))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ refreshUser: jest.fn().mockResolvedValue(undefined) }) }))
const talk = api.talk as jest.Mocked<typeof api.talk>

let clock = 0
const said = (id: string, name: string, over: Partial<TalkComment> = {}): TalkComment => ({
  id,
  author: { id: `p-${name}`, name, avatar: { kind: 'initial' } },
  body: `${name} says ${id}`,
  gif_slug: null,
  mentions: [],
  created_at: new Date(Date.UTC(2026, 0, 1, 0, clock++)).toISOString(),
  can_delete: false,
  reply_to: null,
  reactions: [],
  ...over,
})
const loaded = (comments: TalkComment[], over: Partial<Talk> = {}): Talk => ({
  diary_name: 'Nora’s Diary', reactions: [], comments, has_earlier: false, earlier: null, gif_key: null, ...over,
})
const under = (id: string, name: string, to: string, over: Partial<TalkComment> = {}) => said(id, name, { reply_to: to, ...over })

const scroll = jest.fn()
beforeEach(() => {
  clock = 0
  Element.prototype.scrollIntoView = scroll
  window.location.hash = ''
})
afterEach(() => jest.resetAllMocks())

async function show(comments: TalkComment[], over: Partial<Talk> = {}) {
  talk.get.mockResolvedValueOnce(loaded(comments, over))
  await act(async () => { render(<section id="comments"><EntryTalk entryId="e1" alwaysOpen /></section>) })
}
const button = (name: string | RegExp, within_: HTMLElement = document.body) => within(within_).getByRole('button', { name })
const press = (name: string | RegExp, at?: HTMLElement) => act(async () => { fireEvent.click(button(name, at)) })
const replyBox = (name = 'Mary') => screen.getByRole('textbox', { name: `Reply to ${name}` })
const type = (at: HTMLElement, value: string) => fireEvent.change(at, { target: { value } })
const send = (at: HTMLElement) => act(async () => { fireEvent.submit(at.closest('form')!) })
const thread = (id: string) => document.getElementById(`comment-${id}`)!

it('shows replies under their comment, in the order written, without a Reply of their own', async () => {
  const [a, b] = [said('a', 'Mary'), said('b', 'Ana')]
  await show([a, under('a2', 'Joe', 'a'), b, under('a3', 'Sam', 'a')])
  expect(screen.getAllByText(/ says /).map((p) => p.textContent)).toEqual([
    'Mary says a', 'Joe says a2', 'Sam says a3', 'Ana says b',
  ])
  expect(within(thread('a')).getByRole('list', { name: 'Replies to Mary' })).toContainElement(thread('a3'))
  expect(screen.getAllByRole('button', { name: /^Reply to/ })).toHaveLength(2)
})

it('sends a reply, shows it under the comment and puts the box away', async () => {
  await show([said('a', 'Mary'), said('b', 'Ana')])
  await press('Reply to Mary')
  expect(replyBox()).toHaveFocus()
  type(replyBox(), ' She does! ')
  talk.comment.mockResolvedValueOnce(under('n', 'Sam', 'a'))
  await send(replyBox())
  expect(talk.comment).toHaveBeenCalledWith('e1', 'She does!', [], undefined, 'a')
  expect(thread('a')).toContainElement(thread('n'))
  expect(screen.queryByRole('textbox', { name: 'Reply to Mary' })).toBeNull()
  expect(button('Reply to Mary')).toHaveFocus()
})

it('keeps what is written in each box, one reply box at a time', async () => {
  await show([said('a', 'Mary'), said('b', 'Ana')])
  const main = screen.getByRole('textbox', { name: 'Write a comment' })
  type(main, 'for everyone')
  await press('Reply to Mary')
  type(replyBox(), 'for Mary')
  await press('Reply to Ana')
  expect(screen.queryByRole('textbox', { name: 'Reply to Mary' })).toBeNull()
  expect(replyBox('Ana')).toHaveValue('')
  await press('Reply to Mary')
  expect(replyBox()).toHaveValue('for Mary')
  talk.comment.mockResolvedValueOnce(said('n', 'Sam'))
  await send(main)
  expect(talk.comment).toHaveBeenCalledWith('e1', 'for everyone', [])
  expect(replyBox()).toHaveValue('for Mary')
})

it.each([
  ['comment_deleted', 409, 'That comment was deleted, so your reply was not sent.'],
  ['boom', 500, 'Your comment was not sent. Try again.'],
])('one that is refused (%s) says so by its box and keeps the text', async (code, status, words) => {
  await show([said('a', 'Mary'), said('b', 'Ana')])
  await press('Reply to Mary')
  type(replyBox(), 'Where?')
  talk.comment.mockRejectedValueOnce(new ApiError(status, code, code))
  await send(replyBox())
  expect(within(thread('a')).getByRole('alert')).toHaveTextContent(words)
  expect(replyBox()).toHaveValue('Where?')
})

it('asks for a name by the box, then the same reply goes', async () => {
  await show([said('a', 'Mary')])
  await press('Reply to Mary')
  type(replyBox(), 'Where?')
  talk.comment.mockRejectedValueOnce(new ApiError(409, 'display_name_required', 'display_name_required'))
  await send(replyBox())
  const name = within(thread('a')).getByLabelText('What should the family call you?')
  type(name, 'Joe')
  talk.comment.mockResolvedValueOnce(under('n', 'Joe', 'a'))
  await send(name)
  expect(talk.comment).toHaveBeenLastCalledWith('e1', 'Where?', [], undefined, 'a')
  expect(thread('a')).toContainElement(thread('n'))
})

describe('deleting', () => {
  const comments = () => [said('a', 'Mary', { can_delete: true }), under('a2', 'Joe', 'a', { can_delete: true }), under('a3', 'Ana', 'a'), said('b', 'Ana', { can_delete: true })]
  let ask: jest.SpyInstance
  beforeEach(() => { ask = jest.spyOn(window, 'confirm').mockReturnValue(true) })

  it('says how many replies go along, and takes them away', async () => {
    await show(comments())
    await press('Delete', thread('a').querySelector<HTMLElement>('.talk-said')!)
    expect(ask).toHaveBeenCalledWith('Delete this comment and its 2 replies? This cannot be undone.')
    expect(screen.getAllByText(/ says /).map((p) => p.textContent)).toEqual(['Ana says b'])
  })

  it('one reply goes alone, and then the comment has one', async () => {
    await show(comments())
    await press('Delete', thread('a2'))
    expect(ask).toHaveBeenLastCalledWith('Delete this reply? This cannot be undone.')
    await press('Delete', thread('a').querySelector<HTMLElement>('.talk-said')!)
    expect(ask).toHaveBeenLastCalledWith('Delete this comment and its reply? This cannot be undone.')
    await press('Delete', thread('b'))
    expect(ask).toHaveBeenLastCalledWith('Delete this comment? This cannot be undone.')
  })

  it('counts them all in the Feed', async () => {
    talk.get.mockResolvedValueOnce(loaded(comments()))
    render(<EntryTalk entryId="e1" start={{ reactions: [], comments: 4 }} />)
    await press('💬 4 comments')
    await press('Delete', thread('a').querySelector<HTMLElement>('.talk-said')!)
    expect(button('💬 1 comment')).toBeInTheDocument()
  })
})

describe('reacting to a comment', () => {
  const pick = async (from: string, kind: string) => {
    await press(from)
    await press(kind, screen.getByRole('group', { name: 'Reactions' }))
  }

  it('picks one, changes it and takes it back', async () => {
    await show([said('a', 'Mary', { reactions: [{ kind: 'love', name: 'Joe', mine: false }] }), under('a2', 'Joe', 'a')])
    expect(screen.getByText('❤️ Joe')).toBeInTheDocument()
    talk.reactToComment.mockResolvedValueOnce([{ kind: 'love', name: 'Joe', mine: false }, { kind: 'laugh', name: 'Sam', mine: true }])
    await pick('React to Mary’s comment', 'Laugh')
    expect(talk.reactToComment).toHaveBeenCalledWith('e1', 'a', 'laugh')
    expect(within(thread('a')).getByText('❤️ Joe · 😂 You')).toBeInTheDocument()
    talk.unreactToComment.mockResolvedValueOnce([])
    await pick('😂 Laugh, your reaction to Mary’s comment', 'Laugh')
    expect(talk.unreactToComment).toHaveBeenCalledWith('e1', 'a')
    expect(screen.queryByText(/You/)).toBeNull()
  })

  it('goes back when it was not saved, and says so there', async () => {
    await show([said('a', 'Mary'), under('a2', 'Joe', 'a')])
    talk.reactToComment.mockRejectedValueOnce(new Error('offline'))
    await pick('React to Joe’s reply', 'Love')
    expect(screen.queryByText('❤️ You')).toBeNull()
    expect(within(thread('a')).getByRole('alert')).toHaveTextContent('Your reaction was not saved. Try again.')
  })
})

describe('earlier ones', () => {
  it('asks with what the server gave, and puts them in the order written without repeats', async () => {
    const [a, b, c] = [said('a', 'Mary'), said('b', 'Ana'), said('c', 'Joe')]
    await show([a, under('a2', 'Sam', 'a'), c], { has_earlier: true, earlier: 'cursor' })
    talk.get.mockResolvedValueOnce(loaded([b, c]))
    talk.get.mockResolvedValueOnce(loaded([a, under('a2', 'Sam', 'a'), c], { has_earlier: true, earlier: 'cursor' }))
    await press('Show earlier comments')
    expect(talk.get).toHaveBeenNthCalledWith(2, 'e1', 'cursor')
    expect(screen.getAllByText(/ says /).map((p) => p.textContent)).toEqual([
      'Mary says a', 'Sam says a2', 'Ana says b', 'Joe says c',
    ])
    expect(screen.queryByRole('button', { name: 'Show earlier comments' })).toBeNull()
  })
})

it('one that was answered after this page loaded is not left out', async () => {
  const [a, b, c] = [said('a', 'Mary'), said('b', 'Ana'), said('c', 'Joe')]
  await show([c], { has_earlier: true, earlier: 'cursor' })
  // Ana's reply made "a" the newest: the page before the cursor no longer has it.
  talk.get.mockResolvedValueOnce(loaded([b]))
  talk.get.mockResolvedValueOnce(loaded([a, under('a2', 'Ana', 'a'), c], { has_earlier: true, earlier: 'other' }))
  await press('Show earlier comments')
  expect(screen.getAllByText(/ says /).map((p) => p.textContent)).toEqual(['Mary says a', 'Ana says a2', 'Ana says b', 'Joe says c'])
  expect(screen.queryByRole('button', { name: 'Show earlier comments' })).toBeNull()
})

describe('opened from a notice', () => {
  it('still goes there when the comments load only at the second try', async () => {
    window.location.hash = '#comment-a'
    talk.get.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await act(async () => { render(<section id="comments"><EntryTalk entryId="e1" alwaysOpen /></section>) })
    talk.get.mockResolvedValueOnce(loaded([said('a', 'Mary')]))
    await press('Try again')
    expect(scroll.mock.contexts.at(-1)).toBe(thread('a'))
    expect(thread('a')).toHaveClass('talk-here')
  })

  it('with the entry on screen and no connection, goes to where it says so', async () => {
    await show([said('a', 'Mary')])
    expect(scroll).not.toHaveBeenCalled()
    talk.get.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await act(async () => showComments('e1', 'a2'))
    expect(scroll.mock.contexts.at(-1)).toHaveAttribute('id', 'comments')
    expect(screen.getByRole('alert')).toHaveTextContent('Comments could not be loaded.')
  })

  it('goes to that reply, also when it is among the earlier ones', async () => {
    window.location.hash = '#comment-a2'
    talk.get.mockResolvedValueOnce(loaded([said('b', 'Ana')], { has_earlier: true, earlier: 'cursor' }))
    talk.get.mockResolvedValueOnce(loaded([said('a', 'Mary'), under('a2', 'Joe', 'a')]))
    await act(async () => { render(<section id="comments"><EntryTalk entryId="e1" alwaysOpen /></section>) })
    await waitFor(() => expect(scroll.mock.contexts.at(-1)).toBe(thread('a2')))
    expect(thread('a2')).toHaveClass('talk-here')
  })

  it('goes to the comments when it is gone', async () => {
    window.location.hash = '#comment-gone'
    await show([said('b', 'Ana')])
    expect(scroll.mock.contexts.at(-1)).toHaveAttribute('id', 'comments')
  })

  it('with the entry on screen, brings it in and keeps what is being written', async () => {
    await show([said('a', 'Mary')])
    await press('Reply to Mary')
    type(replyBox(), 'half a')
    talk.get.mockResolvedValueOnce(loaded([said('a', 'Mary'), under('a2', 'Joe', 'a')]))
    await act(async () => showComments('e1', 'a2'))
    expect(scroll.mock.contexts.at(-1)).toBe(thread('a2'))
    expect(replyBox()).toHaveValue('half a')
  })
})

it('says who is still tagged when a reply that goes along named them', async () => {
  const ask = jest.spyOn(window, 'confirm').mockReturnValue(true)
  await show([said('a', 'Mary', { can_delete: true }), under('a2', 'Joe', 'a', { mentions: ['Kate'] })], { guests: ['Kate'], can_tag: true })
  await press('Delete')
  expect(ask).toHaveBeenCalledWith(
    'Delete this comment and its reply? This cannot be undone. Kate is still tagged, and can still open this entry.',
  )
})

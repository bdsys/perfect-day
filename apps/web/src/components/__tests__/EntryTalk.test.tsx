import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { EntryTalk } from '@/components/EntryTalk'
import { api, ApiError, type Reaction, type Talk, type TalkComment } from '@/lib/api'
import { showComments } from '@/lib/talk'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: {
    talk: { get: jest.fn(), seen: jest.fn(), react: jest.fn(), unreact: jest.fn(), comment: jest.fn(), deleteComment: jest.fn() },
    auth: { updateProfile: jest.fn() },
    people: { avatar: jest.fn() },
  },
}))
const mockRefreshUser = jest.fn()
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ refreshUser: mockRefreshUser }) }))

const talk = api.talk as jest.Mocked<typeof api.talk>
const updateProfile = api.auth.updateProfile as jest.Mock

const reaction = (kind: Reaction['kind'], name: string, mine = false): Reaction => ({ kind, name, mine })
const said = (id: string, name: string, body: string, can_delete = false): TalkComment => ({
  id,
  author: { id: `p-${name}`, name, avatar: { kind: 'initial' } },
  body,
  gif_slug: null,
  mentions: [],
  created_at: new Date().toISOString(),
  can_delete,
})
const loaded = (over: Partial<Talk> = {}): Talk => ({
  diary_name: 'Nora’s Diary',
  reactions: [],
  comments: [],
  has_earlier: false,
  gif_key: null,
  ...over,
})
const start = (reactions: Reaction[] = [], comments = 0) => ({ reactions, comments })
const needsName = new ApiError(409, 'display_name_required', 'display_name_required')

beforeEach(() => {
  mockRefreshUser.mockResolvedValue(undefined)
  updateProfile.mockResolvedValue({})
})
afterEach(() => jest.resetAllMocks())

const button = (name: string | RegExp) => screen.getByRole('button', { name })
const box = () => screen.getByRole('textbox', { name: 'Write a comment' })
async function openComments(name: string | RegExp = /comment/i) {
  await act(async () => fireEvent.click(button(name)))
}
async function pick(label: string, from: string | RegExp = 'React') {
  fireEvent.click(button(from))
  await act(async () => fireEvent.click(within(screen.getByRole('group', { name: 'Reactions' })).getByRole('button', { name: label })))
}

describe('reacting', () => {
  it('picks one, changes it and takes it back', async () => {
    render(<EntryTalk entryId="e1" start={start([reaction('laugh', 'Leo')])} />)
    expect(screen.getByText('😂 Leo')).toBeInTheDocument()

    talk.react.mockResolvedValueOnce([reaction('laugh', 'Leo'), reaction('love', 'Mary', true)])
    await pick('Love')
    expect(talk.react).toHaveBeenCalledWith('e1', 'love')
    expect(screen.getByText('❤️ You · 😂 Leo')).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Reactions' })).toBeNull()

    talk.react.mockResolvedValueOnce([reaction('laugh', 'Leo'), reaction('yay', 'Mary', true)])
    await pick('Yay', '❤️ Love')
    expect(screen.getByText('😂 Leo · 🎉 You')).toBeInTheDocument()

    talk.unreact.mockResolvedValueOnce([reaction('laugh', 'Leo')])
    await pick('Yay', '🎉 Yay')
    expect(talk.unreact).toHaveBeenCalledWith('e1')
    expect(screen.getByText('😂 Leo')).toBeInTheDocument()
    expect(button('React')).toBeInTheDocument()
  })

  it('shows at once, and goes back when the server says no', async () => {
    render(<EntryTalk entryId="e1" start={start()} />)
    let refuse: (e: Error) => void = () => {}
    talk.react.mockReturnValueOnce(new Promise((_, no) => (refuse = no)))
    await pick('Love')
    expect(screen.getByText('❤️ You')).toBeInTheDocument()
    fireEvent.click(button('❤️ Love')) // one at a time
    expect(screen.queryByRole('group', { name: 'Reactions' })).toBeNull()
    await act(async () => refuse(new TypeError('Failed to fetch')))
    expect(screen.queryByText('❤️ You')).toBeNull()
    expect(button('React')).toBeEnabled()
    expect(screen.getByRole('alert')).toHaveTextContent('Your reaction was not saved. Try again.')
  })

  it('Escape closes the choices and goes back to the button', () => {
    render(<EntryTalk entryId="e1" start={start()} />)
    fireEvent.click(button('React'))
    fireEvent.keyDown(screen.getByRole('button', { name: 'Love' }), { key: 'Escape' })
    expect(screen.queryByRole('group', { name: 'Reactions' })).toBeNull()
    expect(button('React')).toHaveFocus()
  })

  it('the button keeps the focus while the choice is being saved', async () => {
    render(<EntryTalk entryId="e1" start={start()} />)
    talk.react.mockReturnValueOnce(new Promise(() => {}))
    await pick('Love')
    // A disabled button loses it: the keyboard would start again from the top of the page.
    expect(button('❤️ Love')).not.toHaveAttribute('disabled')
    expect(button('❤️ Love')).toHaveAttribute('aria-disabled', 'true')
    expect(button('❤️ Love')).toHaveFocus()
  })

  it('one that was not saved says so above the comments', async () => {
    render(<EntryTalk entryId="e1" start={start([], 1)} />)
    talk.get.mockResolvedValue(loaded({ comments: [said('c1', 'Ana', 'Hi')] }))
    await openComments()
    talk.react.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await pick('Love')
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('Your reaction was not saved. Try again.')
    expect(alert.compareDocumentPosition(screen.getByText('Hi'))).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  })

  describe('a tap outside', () => {
    beforeEach(() => jest.useFakeTimers())
    afterEach(() => jest.useRealTimers())
    const choices = () => screen.queryByRole('group', { name: 'Reactions' })
    const settle = () => act(() => { jest.advanceTimersByTime(1000) })

    it('closes the choices, once the tap itself has landed', () => {
      render(<><p>elsewhere</p><EntryTalk entryId="e1" start={start()} /></>)
      fireEvent.click(button('React'))
      fireEvent.pointerUp(screen.getByText('elsewhere'))
      // Closing moves what is below, so not between the finger lifting and the click.
      expect(choices()).toBeInTheDocument()
      settle()
      expect(choices()).toBeNull()
    })

    it('one inside does not', () => {
      render(<EntryTalk entryId="e1" start={start()} />)
      fireEvent.pointerUp(button('React'))
      fireEvent.click(button('React'))
      fireEvent.pointerUp(choices()!)
      settle()
      expect(choices()).toBeInTheDocument()
    })
  })
})

describe('comments', () => {
  it('asks the server nothing until they are opened, then shows them oldest first', async () => {
    render(<EntryTalk entryId="e1" start={start([], 2)} />)
    expect(talk.get).not.toHaveBeenCalled()
    talk.get.mockResolvedValue(loaded({ comments: [said('c1', 'Ana', 'So high!'), said('c2', 'Mary', 'Which books?', true)] }))
    await openComments('💬 2 comments')
    const items = screen.getAllByRole('listitem')
    expect(items.map((i) => i.textContent)).toEqual([
      expect.stringContaining('So high!'),
      expect.stringContaining('Which books?'),
    ])
    expect(within(items[0]).getByText('Ana')).toBeInTheDocument()
    expect(within(items[0]).queryByRole('button')).toBeNull()
    expect(within(items[1]).getByRole('button', { name: 'Delete' })).toBeInTheDocument()
    expect(screen.getByText('Everyone in Nora’s Diary can see comments and who wrote them.')).toBeInTheDocument()
    expect(screen.queryByText(/Only people who can edit/)).toBeNull()

    await openComments('💬 2 comments')
    expect(screen.queryByRole('listitem')).toBeNull()
  })

  it('on a private entry, says who sees comments now and what happens to them later', async () => {
    talk.get.mockResolvedValue(loaded({}))
    render(<EntryTalk entryId="e1" alwaysOpen justUs />)
    expect(
      await screen.findByText(
        'Only people who can edit this diary can see comments here. If the entry is shared with everyone, its comments are too.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByText(/Everyone in/)).toBeNull()
  })

  it('says Comment when there are none, and counts in the singular', async () => {
    const { unmount } = render(<EntryTalk entryId="e1" start={start()} />)
    expect(button('💬 Comment')).toBeInTheDocument()
    unmount()
    render(<EntryTalk entryId="e1" start={start([], 1)} />)
    expect(button('💬 1 comment')).toBeInTheDocument()
  })

  it('shows earlier ones above', async () => {
    render(<EntryTalk entryId="e1" start={start([], 3)} />)
    talk.get.mockResolvedValueOnce(loaded({ comments: [said('c3', 'Ana', 'Third')], has_earlier: true }))
    await openComments()
    talk.get.mockResolvedValueOnce(loaded({ comments: [said('c1', 'Ana', 'First'), said('c2', 'Ana', 'Second')] }))
    await act(async () => fireEvent.click(button('Show earlier comments')))
    expect(talk.get).toHaveBeenLastCalledWith('e1', 'c3')
    expect(screen.getAllByText(/First|Second|Third/).map((n) => n.textContent)).toEqual(['First', 'Second', 'Third'])
    expect(screen.queryByRole('button', { name: 'Show earlier comments' })).toBeNull()
    expect(button('💬 3 comments')).toBeInTheDocument()
  })

  it('shows earlier ones even when the oldest on screen was deleted meanwhile', async () => {
    const gone = new ApiError(400, 'invalid_cursor', 'invalid_cursor')
    render(<EntryTalk entryId="e1" start={start([], 4)} />)
    talk.get.mockResolvedValueOnce(
      loaded({ comments: [said('c2', 'Ana', 'Second'), said('c3', 'Ana', 'Third'), said('c4', 'Ana', 'Fourth')], has_earlier: true }),
    )
    await openComments()
    talk.get.mockRejectedValueOnce(gone).mockRejectedValueOnce(gone)
    talk.get.mockResolvedValueOnce(loaded({ comments: [said('c1', 'Ana', 'First')] }))
    await act(async () => fireEvent.click(button('Show earlier comments')))
    expect(talk.get.mock.calls.slice(1)).toEqual([['e1', 'c2'], ['e1', 'c3'], ['e1', 'c4']])
    expect(screen.getAllByText(/First|Second|Third|Fourth/).map((n) => n.textContent)).toEqual(['First', 'Fourth'])
    expect(screen.queryByRole('alert')).toBeNull()
    expect(button('💬 2 comments')).toBeInTheDocument()
  })

  it('starts over when every comment on screen is gone', async () => {
    render(<EntryTalk entryId="e1" start={start([], 2)} />)
    talk.get.mockResolvedValueOnce(loaded({ comments: [said('c2', 'Mary', 'Second', true)], has_earlier: true }))
    await openComments()
    jest.spyOn(window, 'confirm').mockReturnValueOnce(true)
    talk.deleteComment.mockResolvedValueOnce(undefined)
    await act(async () => fireEvent.click(button('Delete')))
    talk.get.mockResolvedValueOnce(loaded({ comments: [said('c1', 'Ana', 'First')] }))
    await act(async () => fireEvent.click(button('Show earlier comments')))
    expect(talk.get).toHaveBeenLastCalledWith('e1', undefined)
    expect(screen.getByText('First')).toBeInTheDocument()
    expect(button('💬 1 comment')).toBeInTheDocument()
  })

  it('earlier ones that do not load can be tried again', async () => {
    render(<EntryTalk entryId="e1" start={start([], 2)} />)
    talk.get.mockResolvedValueOnce(loaded({ comments: [said('c2', 'Ana', 'Second')], has_earlier: true }))
    await openComments()
    talk.get.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await act(async () => fireEvent.click(button('Show earlier comments')))
    expect(screen.getByRole('alert')).toHaveTextContent('Earlier comments could not be loaded. Try again.')
    expect(screen.getByText('Second')).toBeInTheDocument()
    expect(button('Show earlier comments')).toBeEnabled()
  })

  it('sends one, shows it and empties the box; a double tap sends once', async () => {
    render(<EntryTalk entryId="e1" start={start()} />)
    talk.get.mockResolvedValue(loaded())
    await openComments()
    expect(button('Send')).toBeDisabled()
    fireEvent.change(box(), { target: { value: '   ' } })
    expect(button('Send')).toBeDisabled()

    let answer: (c: TalkComment) => void = () => {}
    talk.comment.mockReturnValueOnce(new Promise((ok) => (answer = ok)))
    fireEvent.change(box(), { target: { value: 'So high!' } })
    fireEvent.click(button('Send'))
    fireEvent.submit(box().closest('form')!)
    expect(talk.comment).toHaveBeenCalledTimes(1)
    expect(talk.comment).toHaveBeenCalledWith('e1', 'So high!', [])
    await act(async () => answer(said('c9', 'Mary', 'So high!', true)))
    expect(box()).toHaveValue('')
    expect(within(screen.getByRole('listitem')).getByText('So high!')).toBeInTheDocument()
    expect(button('💬 1 comment')).toBeInTheDocument()
  })

  it.each([
    ['So high! And again', 'And again'],
    ['Something else', 'Something else'],
  ])('keeps what is typed while one is being sent: %s', async (typed, left) => {
    render(<EntryTalk entryId="e1" start={start()} />)
    talk.get.mockResolvedValue(loaded())
    await openComments()
    let answer: (c: TalkComment) => void = () => {}
    talk.comment.mockReturnValueOnce(new Promise((ok) => (answer = ok)))
    fireEvent.change(box(), { target: { value: 'So high!' } })
    fireEvent.click(button('Send'))
    fireEvent.change(box(), { target: { value: typed } })
    await act(async () => answer(said('c9', 'Mary', 'So high!', true)))
    expect(box()).toHaveValue(left)
  })

  it.each([
    [new TypeError('Failed to fetch'), 'Your comment was not sent. Try again.'],
    [new ApiError(429, 'too many'), 'That was a lot of comments. Wait a minute, then send it again.'],
    [new ApiError(404, 'not_found'), 'This entry is no longer shared, so your comment was not sent.'],
  ])('one that could not be sent stays in the box: %s', async (error, words) => {
    render(<EntryTalk entryId="e1" start={start()} />)
    talk.get.mockResolvedValue(loaded())
    await openComments()
    talk.comment.mockRejectedValueOnce(error)
    fireEvent.change(box(), { target: { value: 'So high!' } })
    await act(async () => fireEvent.click(button('Send')))
    expect(screen.getByRole('alert')).toHaveTextContent(words)
    expect(box()).toHaveValue('So high!')
    expect(button('Send')).toBeEnabled()
  })

  it('shows what looks like HTML as it was typed, and keeps line breaks', async () => {
    render(<EntryTalk entryId="e1" start={start([], 1)} />)
    talk.get.mockResolvedValue(loaded({ comments: [said('c1', 'Ana', '<b>hi</b>\nthere')] }))
    await openComments()
    const body = screen.getByText((_, node) => node?.textContent === '<b>hi</b>\nthere' && node.children.length === 0)
    expect(body).toHaveClass('talk-body')
  })

  it('asks before deleting', async () => {
    render(<EntryTalk entryId="e1" start={start([], 1)} />)
    talk.get.mockResolvedValue(loaded({ comments: [said('c1', 'Mary', 'Oops', true)] }))
    await openComments()
    const confirm = jest.spyOn(window, 'confirm').mockReturnValueOnce(false)
    await act(async () => fireEvent.click(button('Delete')))
    expect(talk.deleteComment).not.toHaveBeenCalled()

    confirm.mockReturnValueOnce(true)
    talk.deleteComment.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await act(async () => fireEvent.click(button('Delete')))
    expect(screen.getByRole('alert')).toHaveTextContent('The comment was not deleted. Try again.')
    expect(screen.getByText('Oops')).toBeInTheDocument()

    confirm.mockReturnValueOnce(true)
    talk.deleteComment.mockRejectedValueOnce(new ApiError(404, 'not_found')) // already gone
    await act(async () => fireEvent.click(button('Delete')))
    expect(talk.deleteComment).toHaveBeenLastCalledWith('e1', 'c1')
    expect(screen.queryByText('Oops')).toBeNull()
    expect(button('💬 Comment')).toBeInTheDocument()
  })

  it('can be tried again when they do not load', async () => {
    render(<EntryTalk entryId="e1" start={start([], 1)} />)
    talk.get.mockRejectedValueOnce(new Error('no'))
    await openComments()
    expect(screen.getByRole('alert')).toHaveTextContent('Comments could not be loaded.')
    talk.get.mockResolvedValueOnce(loaded({ comments: [said('c1', 'Ana', 'Hi')] }))
    await act(async () => fireEvent.click(button('Try again')))
    expect(screen.getByText('Hi')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('someone without a name', () => {
  const name = () => screen.getByRole('textbox', { name: 'What should the family call you?' })

  it('is asked once, then the reaction goes through', async () => {
    render(<EntryTalk entryId="e1" start={start()} />)
    talk.react.mockRejectedValueOnce(needsName)
    await pick('Love')
    expect(screen.queryByText('❤️ You')).toBeNull()
    expect(name()).toHaveFocus()
    talk.react.mockResolvedValueOnce([reaction('love', 'Grandma', true)])
    fireEvent.change(name(), { target: { value: ' Grandma ' } })
    await act(async () => fireEvent.click(button('Save')))
    expect(updateProfile).toHaveBeenCalledWith({ display_name: 'Grandma' })
    expect(mockRefreshUser).toHaveBeenCalled()
    expect(talk.react).toHaveBeenLastCalledWith('e1', 'love')
    expect(screen.getByText('❤️ You')).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: /call you/ })).toBeNull()
  })

  it('is asked once, then the comment goes through', async () => {
    render(<EntryTalk entryId="e1" start={start()} />)
    talk.get.mockResolvedValue(loaded())
    await openComments()
    talk.comment.mockRejectedValueOnce(needsName)
    fireEvent.change(box(), { target: { value: 'So high!' } })
    await act(async () => fireEvent.click(button('Send')))
    expect(box()).toHaveValue('So high!')

    updateProfile.mockRejectedValueOnce(new Error('no'))
    fireEvent.change(name(), { target: { value: 'Grandma' } })
    await act(async () => fireEvent.click(button('Save')))
    expect(screen.getByRole('alert')).toHaveTextContent('Your name was not saved. Try again.')

    talk.comment.mockResolvedValueOnce(said('c1', 'Grandma', 'So high!', true))
    await act(async () => fireEvent.click(button('Save')))
    expect(screen.getByRole('listitem')).toHaveTextContent('So high!')
    expect(box()).toHaveValue('')
  })

  it('can decide not to', async () => {
    render(<EntryTalk entryId="e1" start={start()} />)
    talk.react.mockRejectedValueOnce(needsName)
    await pick('Love')
    fireEvent.click(button('Cancel'))
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(updateProfile).not.toHaveBeenCalled()
  })
})

it('on the entry’s own page it loads itself and is always open', async () => {
  talk.get.mockResolvedValue(loaded({ reactions: [reaction('love', 'Ana')], comments: [said('c1', 'Ana', 'Hi')] }))
  render(<EntryTalk entryId="e1" alwaysOpen />)
  await waitFor(() => expect(screen.getByText('Hi')).toBeInTheDocument())
  expect(screen.getByText('❤️ Ana')).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Comments' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /💬/ })).toBeNull()
})

it.each([
  ['#comments', 1],
  ['', 0],
])('opened from a notice it scrolls to the comments once they are there: %s', async (hash, times) => {
  const scroll = jest.fn()
  Element.prototype.scrollIntoView = scroll
  window.location.hash = hash
  let answer: (t: Talk) => void = () => {}
  talk.get.mockReturnValue(new Promise((ok) => (answer = ok)))
  render(<section id="comments"><EntryTalk entryId="e1" alwaysOpen /></section>)
  await act(async () => {})
  expect(scroll).not.toHaveBeenCalled()
  await act(async () => answer(loaded({ comments: [said('c1', 'Ana', 'Hi', true)] })))
  expect(scroll).toHaveBeenCalledTimes(times)
  // Not again when something changes later.
  jest.spyOn(window, 'confirm').mockReturnValue(true)
  talk.deleteComment.mockResolvedValue(undefined)
  await act(async () => fireEvent.click(button('Delete')))
  expect(scroll).toHaveBeenCalledTimes(times)
  window.location.hash = ''
})

it('a notice tapped while the entry is open brings the new comment in and keeps what is being written', async () => {
  const scroll = jest.fn()
  Element.prototype.scrollIntoView = scroll
  talk.get.mockResolvedValueOnce(loaded({ comments: [said('c1', 'Ana', 'First')] }))
  render(<section id="comments"><EntryTalk entryId="e1" alwaysOpen /></section>)
  await act(async () => {})
  fireEvent.change(box(), { target: { value: 'Half a thought' } })
  await act(async () => showComments('another-entry'))
  expect(talk.get).toHaveBeenCalledTimes(1)
  talk.get.mockResolvedValueOnce(loaded({ comments: [said('c1', 'Ana', 'First'), said('c2', 'Leo', 'Second')] }))
  await act(async () => showComments('e1'))
  expect(screen.getByText('Second')).toBeInTheDocument()
  expect(box()).toHaveValue('Half a thought')
  expect(scroll).toHaveBeenCalledTimes(1)
})

describe('with somebody tagged from outside the diary (row 148)', () => {
  it('says that they see the comments too', async () => {
    talk.get.mockResolvedValue(loaded({ guests: ['Kate'] }))
    render(<EntryTalk entryId="e1" alwaysOpen />)
    expect(await screen.findByText('Everyone in Nora’s Diary can see comments and who wrote them. Kate, who is tagged, sees the comments too.')).toBeInTheDocument()
  })

  it('names nobody while the entry is just for us: they can’t see it', async () => {
    talk.get.mockResolvedValue(loaded({ guests: ['Kate'] }))
    render(<EntryTalk entryId="e1" alwaysOpen justUs />)
    expect(await screen.findByText(/Only people who can edit this diary/)).not.toHaveTextContent('Kate')
  })

  it('tells the tagged friend who sees comments without naming the diary', async () => {
    talk.get.mockResolvedValue(loaded({ diary_name: null, guests: ['Kate', 'Leo'] }))
    render(<EntryTalk entryId="e1" alwaysOpen />)
    expect(await screen.findByText('Everyone in the diary this is from can see comments and who wrote them. Kate and Leo, who are tagged, see the comments too.')).toBeInTheDocument()
  })

  it('asks again when the tags change, and keeps what is being written', async () => {
    talk.get.mockResolvedValue(loaded())
    const { rerender } = render(<EntryTalk entryId="e1" alwaysOpen tagged="" />)
    await screen.findByText(/Everyone in/)
    fireEvent.change(box(), { target: { value: 'Half a' } })
    talk.get.mockResolvedValue(loaded({ guests: ['Kate'] }))
    rerender(<EntryTalk entryId="e1" alwaysOpen tagged="k" />)
    expect(await screen.findByText(/Kate, who is tagged/)).toBeInTheDocument()
    expect(box()).toHaveValue('Half a')
  })
})

describe('what the diary’s owner has seen (row 155)', () => {
  it('on the entry’s own page, once the comments are on screen', async () => {
    talk.get.mockResolvedValue(loaded({ comments: [said('c1', 'Ana', 'So high!')], as_of: '2026-12-29T10:00:00Z' }))
    talk.seen.mockRejectedValue(new Error('down')) // the marks stay; nothing to tell here
    await act(async () => { render(<EntryTalk entryId="e1" alwaysOpen />) })
    expect(screen.getByText('So high!')).toBeInTheDocument()
    expect(talk.seen).toHaveBeenCalledTimes(1)
    expect(talk.seen).toHaveBeenCalledWith('e1', '2026-12-29T10:00:00Z')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('says nothing for anyone else, or when the comments did not load', async () => {
    talk.get.mockResolvedValue(loaded({ as_of: null }))
    await act(async () => { render(<EntryTalk entryId="e1" alwaysOpen />) })
    talk.get.mockRejectedValue(new Error('down'))
    await act(async () => { render(<EntryTalk entryId="e2" alwaysOpen />) })
    expect(talk.seen).not.toHaveBeenCalled()
  })
})

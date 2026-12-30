import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { EntryTalk } from '@/components/EntryTalk'
import { api, ApiError, type Talk, type TalkComment } from '@/lib/api'
import { getGif, searchGifs, type Gif } from '@/lib/klipy'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { talk: { get: jest.fn(), comment: jest.fn(), mentionable: jest.fn() }, auth: { updateProfile: jest.fn() }, people: { avatar: jest.fn() } },
}))
jest.mock('@/lib/klipy', () => ({ getGif: jest.fn(), searchGifs: jest.fn() }))
let mockUser: { show_gifs?: boolean } | null = null
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: mockUser, refreshUser: () => Promise.resolve() }) }))

const talk = api.talk as jest.Mocked<typeof api.talk>
const search = searchGifs as jest.Mock
const get = getGif as jest.Mock
const gif = (slug: string, title = slug): Gif => ({ slug, title, url: `https://k/${slug}.webp`, still: `https://k/${slug}.jpg`, width: 220, height: 200 })
const said = (id: string, body: string, gif_slug: string | null): TalkComment => ({
  id, author: { id: 'p', name: 'Kate', avatar: { kind: 'initial' } }, body, mentions: [], gif_slug, created_at: new Date().toISOString(), can_delete: false,
})
const loaded = (comments: TalkComment[] = [], gif_key: string | null = 'KEY'): Talk => ({
  diary_name: 'Nora’s Diary', guests: [], reactions: [], comments, has_earlier: false, gif_key,
})
const show = async (t: Talk) => {
  talk.get.mockResolvedValue(t)
  render(<EntryTalk entryId="e1" alwaysOpen />)
  await act(async () => {})
}
const click = async (name: string | RegExp) => { await act(async () => { fireEvent.click(screen.getByRole('button', { name })) }) }
const find = async (words: string) => {
  fireEvent.change(screen.getByPlaceholderText('Search KLIPY'), { target: { value: words } })
  await click('Search')
}

afterEach(() => {
  jest.resetAllMocks()
  mockUser = null
})

describe('reading', () => {
  it('asks KLIPY for nothing until Show GIF is tapped, and hides it again', async () => {
    await show(loaded([said('c1', 'Ha!', 'dance')]))
    expect(screen.getByText('Ha!')).toBeInTheDocument()
    expect(get).not.toHaveBeenCalled()
    expect(document.querySelector('img[src*="//k/"]')).toBeNull()
    expect(screen.getByText(/GIFs come from KLIPY, which sees your internet address when you tap Show GIF\./)).toBeInTheDocument()
    get.mockResolvedValue(gif('dance', 'Happy dance'))
    await click('Show GIF')
    expect(get).toHaveBeenCalledWith('KEY', 'dance')
    expect(screen.getByRole('img', { name: 'Happy dance' })).toHaveAttribute('referrerpolicy', 'no-referrer')
    await click('Hide GIF')
    expect(screen.queryByRole('img', { name: 'Happy dance' })).toBeNull()
  })

  it.each([
    ['gone', () => get.mockResolvedValue(null)],
    ['KLIPY is down', () => get.mockRejectedValue(new Error('x'))],
  ])('says when it can’t be shown: %s', async (_, happens) => {
    await show(loaded([said('c1', 'Ha!', 'dance')]))
    happens()
    await click('Show GIF')
    expect(screen.getByText('This GIF can’t be shown right now.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Show GIF' })).toBeInTheDocument() // to try again
  })

  it('a picture that doesn’t load says so too', async () => {
    await show(loaded([said('c1', '', 'dance')]))
    get.mockResolvedValue(gif('dance', 'Happy dance'))
    await click('Show GIF')
    fireEvent.error(screen.getByRole('img', { name: 'Happy dance' }))
    expect(screen.getByText('This GIF can’t be shown right now.')).toBeInTheDocument()
  })

  it('without a key there is no GIF button, and old ones say so', async () => {
    await show(loaded([said('c1', 'Ha!', 'dance')], null))
    expect(screen.queryByRole('button', { name: /GIF/ })).toBeNull()
    expect(screen.getByText('This GIF can’t be shown right now.')).toBeInTheDocument()
  })

  it('says nothing about KLIPY where there is no GIF', async () => {
    await show(loaded([said('c1', 'Ha!', null)]))
    expect(screen.queryByText(/KLIPY/)).toBeNull()
  })
})

describe('by themselves (row 158)', () => {
  // The comments the browser has said are near the screen.
  let near: () => Promise<void>
  let still = false
  beforeEach(() => {
    mockUser = { show_gifs: true }
    still = false
    const seen: ((e: { isIntersecting: boolean }[]) => void)[] = []
    near = async () => { await act(async () => { seen.forEach((tell) => tell([{ isIntersecting: true }])) }) }
    window.IntersectionObserver = class {
      constructor(tell: (e: { isIntersecting: boolean }[]) => void) { seen.push(tell) }
      observe() {}
      disconnect() {}
    } as unknown as typeof IntersectionObserver
    window.matchMedia = ((query: string) => ({ matches: still && query.includes('reduced-motion'), addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia
    get.mockResolvedValue(gif('dance', 'Happy dance'))
  })
  afterEach(() => {
    delete (window as { IntersectionObserver?: unknown }).IntersectionObserver
    delete (window as { matchMedia?: unknown }).matchMedia
  })
  const dance = () => screen.queryByRole('img', { name: 'Happy dance' })

  it('shows one when it comes near the screen, and hidden it stays hidden', async () => {
    await show(loaded([said('c1', 'Ha!', 'dance')]))
    expect(get).not.toHaveBeenCalled()
    await near()
    expect(get.mock.calls).toEqual([['KEY', 'dance']])
    expect(dance()).toHaveAttribute('referrerpolicy', 'no-referrer')
    expect(screen.getByText(/GIFs come from KLIPY, which sees your internet address\. You can turn them off in/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Profile' })).toHaveAttribute('href', '/profile#gifs')
    await click('Hide GIF')
    await near()
    expect(dance()).toBeNull()
    expect(get).toHaveBeenCalledTimes(1)
    await click('Show GIF')
    expect(dance()).toBeInTheDocument()
  })

  it('on the Feed, a hidden one stays hidden when the comments are closed and opened again', async () => {
    talk.get.mockResolvedValue(loaded([said('c1', 'Ha!', 'dance'), said('c2', 'Me too', 'dance')]))
    render(<EntryTalk entryId="e1" start={{ reactions: [], comments: 2 }} />)
    const comments = () => click(/2 comments/)
    await comments()
    await near()
    expect(screen.getAllByRole('img', { name: 'Happy dance' })).toHaveLength(2)
    await act(async () => { fireEvent.click(screen.getAllByRole('button', { name: 'Hide GIF' })[0]) })
    await comments()
    await comments()
    await near()
    expect(screen.getAllByRole('img', { name: 'Happy dance' })).toHaveLength(1) // the one not hidden
    expect(within(screen.getAllByRole('listitem')[0]).getByRole('button', { name: 'Show GIF' })).toBeInTheDocument()
  })

  it.each([
    ['turned off in Profile', () => { mockUser = { show_gifs: false } }],
    ['a server that doesn’t say', () => { mockUser = {} }],
    ['nobody loaded yet', () => { mockUser = null }],
    ['the device asks for less motion', () => { still = true }],
  ])('waits for a tap: %s', async (_, when) => {
    when()
    await show(loaded([said('c1', 'Ha!', 'dance')]))
    await near()
    expect(get).not.toHaveBeenCalled()
    expect(screen.getByText(/which sees your internet address when you tap Show GIF\./)).toBeInTheDocument()
    await click('Show GIF')
    expect(dance()).toBeInTheDocument()
  })

  it('one that can’t be shown is asked for once, and can be tried again', async () => {
    get.mockResolvedValue(null)
    await show(loaded([said('c1', 'Ha!', 'dance')]))
    await near()
    await near()
    expect(get).toHaveBeenCalledTimes(1)
    expect(screen.getByText('This GIF can’t be shown right now.')).toBeInTheDocument()
    get.mockResolvedValue(gif('dance', 'Happy dance'))
    await click('Show GIF')
    expect(dance()).toBeInTheDocument()
  })

  it('without a key it asks for nothing', async () => {
    await show(loaded([said('c1', 'Ha!', 'dance')], null))
    await near()
    expect(get).not.toHaveBeenCalled()
  })
})

describe('adding', () => {
  const pickDance = async () => {
    search.mockResolvedValue([gif('dance--k6Q7H0SRE', 'Happy dance'), gif('cake--k6Q7H0SRE', 'Cake')])
    get.mockResolvedValue(gif('dance', 'Happy dance'))
    await click('GIF')
    await find('dance')
    await click('Happy dance')
  }

  it('searches only when asked, and sends the plain name with or without words', async () => {
    await show(loaded())
    await click('GIF')
    expect(screen.getByText(/Powered by KLIPY\. It sees your internet address and what you search for\./)).toBeInTheDocument()
    expect(search).not.toHaveBeenCalled()
    await click('GIF')
    await pickDance()
    expect(search).toHaveBeenCalledWith('KEY', 'dance')
    expect(get).toHaveBeenCalledWith('KEY', 'dance--k6Q7H0SRE')
    expect(screen.queryByPlaceholderText('Search KLIPY')).toBeNull() // picked: the search closes
    talk.comment.mockResolvedValue(said('c9', '', 'dance'))
    get.mockClear()
    await click('Send')
    expect(talk.comment).toHaveBeenCalledWith('e1', '', [], 'dance')
    // Yours is on screen at once: this browser has it already.
    expect(within(screen.getByRole('list')).getByRole('img', { name: 'Happy dance' })).toBeInTheDocument()
    expect(get).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: 'Remove GIF' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })

  it('sends who was picked with @ beside the GIF', async () => {
    const kate = { id: 'k', name: 'Kate', opens: false }
    talk.mentionable.mockResolvedValue([kate])
    await show(loaded())
    await pickDance()
    const box = screen.getByRole('textbox', { name: 'Write a comment' })
    await act(async () => { fireEvent.change(box, { target: { value: 'Look @ka', selectionStart: 8 } }) })
    await click('Kate')
    talk.comment.mockResolvedValue(said('c9', 'Look Kate', 'dance'))
    await click('Send')
    expect(talk.comment).toHaveBeenCalledWith('e1', 'Look Kate', [kate], 'dance')
  })

  it('brings the results into view, which open below the edge of a small screen', async () => {
    const scroll = jest.fn()
    Element.prototype.scrollIntoView = scroll
    await show(loaded())
    await click('GIF')
    expect(scroll).not.toHaveBeenCalled()
    search.mockResolvedValue([gif('dance', 'Happy dance')])
    await find('dance')
    expect(scroll).toHaveBeenCalledWith({ block: 'nearest' })
    expect(scroll.mock.contexts[0]).toBe(screen.getByRole('group', { name: 'Add a GIF' }))
  })

  it('a picked GIF can be taken off', async () => {
    await show(loaded())
    await pickDance()
    await click('Remove GIF')
    expect(screen.queryByRole('img', { name: 'Happy dance' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })

  it('a comment that failed keeps the GIF', async () => {
    await show(loaded())
    await pickDance()
    talk.comment.mockRejectedValue(new ApiError(503, 'x', 'x'))
    await click('Send')
    expect(screen.getByRole('alert')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove GIF' })).toBeInTheDocument()
  })

  it('asks for a name first, then sends the same GIF', async () => {
    await show(loaded())
    await pickDance()
    talk.comment.mockRejectedValueOnce(new ApiError(409, 'display_name_required', 'display_name_required'))
    talk.comment.mockResolvedValueOnce(said('c9', '', 'dance'))
    await click('Send')
    fireEvent.change(screen.getByLabelText('What should the family call you?'), { target: { value: 'Kate' } })
    await click('Save')
    await waitFor(() => expect(talk.comment).toHaveBeenLastCalledWith('e1', '', [], 'dance'))
  })

  it('holds Send while the tapped GIF is on its way, so it isn’t left behind', async () => {
    await show(loaded())
    fireEvent.change(screen.getByLabelText('Write a comment'), { target: { value: 'So funny' } })
    search.mockResolvedValue([gif('dance--k6Q7H0SRE', 'Happy dance')])
    let arrive: (g: Gif) => void = () => {}
    get.mockReturnValue(new Promise((ok) => { arrive = ok }))
    await click('GIF')
    await find('dance')
    await click('Happy dance')
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    await act(async () => arrive(gif('dance', 'Happy dance')))
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
  })

  it.each([
    ['it can’t be had', async () => { get.mockResolvedValue(null); await click('Happy dance') }],
    ['the search is closed first', async () => { get.mockReturnValue(new Promise(() => {})); await click('Happy dance'); await click('GIF') }],
    ['something else is searched for', async () => { get.mockReturnValue(new Promise(() => {})); await click('Happy dance'); await find('cake') }],
  ])('gives Send back when %s', async (_, happens) => {
    await show(loaded())
    fireEvent.change(screen.getByLabelText('Write a comment'), { target: { value: 'So funny' } })
    search.mockResolvedValue([gif('dance', 'Happy dance')])
    await click('GIF')
    await find('dance')
    await happens()
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
  })

  it('saving a name after taking the GIF off sends nothing', async () => {
    await show(loaded())
    await pickDance()
    talk.comment.mockRejectedValueOnce(new ApiError(409, 'display_name_required', 'display_name_required'))
    await click('Send')
    await click('Remove GIF')
    fireEvent.change(screen.getByLabelText('What should the family call you?'), { target: { value: 'Kate' } })
    await click('Save')
    expect(talk.comment).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.queryByLabelText('What should the family call you?')).toBeNull()
  })

  it('a slow search doesn’t replace a newer one', async () => {
    await show(loaded())
    await click('GIF')
    let slow: (g: Gif[]) => void = () => {}
    search.mockReturnValueOnce(new Promise((ok) => { slow = ok })).mockResolvedValueOnce([gif('new', 'New')])
    await find('old')
    await find('new')
    await act(async () => slow([gif('old', 'Old')]))
    expect(screen.getByRole('button', { name: 'New' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Old' })).toBeNull()
  })

  it.each([
    ['nothing found', () => search.mockResolvedValue([]), 'No GIFs found. Try other words.'],
    ['KLIPY is down', () => search.mockRejectedValue(new Error('x')), 'GIFs could not be searched. Try again.'],
  ])('says so: %s', async (_, happens, text) => {
    await show(loaded())
    await click('GIF')
    happens()
    await find('zzz')
    expect(screen.getByText(text)).toBeInTheDocument()
  })

  it('one that can’t be picked says so and leaves the search open', async () => {
    await show(loaded())
    search.mockResolvedValue([gif('dance--k6Q7H0SRE', 'Happy dance')])
    get.mockResolvedValue(null)
    await click('GIF')
    await find('dance')
    await click('Happy dance')
    expect(screen.getByText('That GIF could not be added. Pick another.')).toBeInTheDocument()
  })

  it('Escape closes the search and goes back to its button', async () => {
    await show(loaded())
    await click('GIF')
    fireEvent.keyDown(screen.getByPlaceholderText('Search KLIPY'), { key: 'Escape' })
    expect(screen.queryByPlaceholderText('Search KLIPY')).toBeNull()
    expect(screen.getByRole('button', { name: 'GIF' })).toHaveFocus()
  })
})

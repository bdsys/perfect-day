import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { api } from '@/lib/api'
import FeedPage from '../page'

const mockReplace = jest.fn()
const mockRouter = { replace: mockReplace }
let mockAuth: { user: { id: string } | null; loading: boolean }
let mockFeed: { summary: unknown; refresh: jest.Mock }
jest.mock('next/navigation', () => ({ useRouter: () => mockRouter }))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))
jest.mock('@/lib/feed-summary', () => ({ useFeedSummary: () => mockFeed }))
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null }))
jest.mock('@/components/FeedCard', () => ({
  FeedCard: ({ entry, isNew, newPhotos }: { entry: { id: string }; isNew: boolean; newPhotos?: number }) => (
    <article>{`${entry.id}${isNew ? ' New' : ''}${newPhotos ? ` ${newPhotos} photos` : ''}`}</article>
  ),
}))
jest.mock('@/lib/api', () => ({
  api: {
    feed: { list: jest.fn(), newest: jest.fn(), seen: jest.fn() },
    onThisDay: { feed: jest.fn() },
    selfShares: { list: jest.fn() },
  },
}))

const list = api.feed.list as jest.Mock
const seen = api.feed.seen as jest.Mock
const onThisDay = api.onThisDay.feed as jest.Mock
const page = (ids: string[], over = {}) => ({
  entries: ids.map((id) => ({ id })),
  next_cursor: null,
  as_of: 'T1',
  new_entry_ids: [],
  has_shared_diaries: true,
  ...over,
})
const summary = (new_entries: number, own: { id: string; name: string }[] = []) => ({
  new_entries, home: '/feed', own_diaries: own,
})
const cards = () => screen.queryAllByRole('article').map((c) => c.textContent)

beforeEach(() => {
  window.scrollTo = jest.fn()
  mockReplace.mockClear()
  mockAuth = { user: { id: 'u1' }, loading: false }
  mockFeed = { summary: summary(0), refresh: jest.fn().mockResolvedValue(null) }
  list.mockReset().mockResolvedValue(page(['e2', 'e1'], { new_entry_ids: ['e2'] }))
  seen.mockReset().mockResolvedValue(undefined)
  ;(api.selfShares.list as jest.Mock).mockReset().mockResolvedValue({ entries: [] })
  onThisDay.mockReset().mockResolvedValue({ kind: 'years', memories: [] })
})

it('shows the entries in order, marks the new ones, and clears the counter', async () => {
  render(<FeedPage />)
  await waitFor(() => expect(mockFeed.refresh).toHaveBeenCalled())
  expect(seen).toHaveBeenCalledWith('T1')
  expect(cards()).toEqual(['e2 New', 'e1']) // still marked after the counter cleared
})

it('loads older entries, never the same one twice', async () => {
  list.mockResolvedValueOnce(page(['e3', 'e2'], { next_cursor: 'C' }))
  list.mockResolvedValueOnce(page(['e2', 'e1'], { new_entry_ids: null }))
  render(<FeedPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Load older entries' }))
  await waitFor(() => expect(cards()).toEqual(['e3', 'e2', 'e1']))
  expect(list).toHaveBeenLastCalledWith('C')
  expect(seen).toHaveBeenCalledTimes(1)
  expect(screen.queryByRole('button', { name: 'Load older entries' })).toBeNull()
})

it('older entries that fail to load can be tried again', async () => {
  list.mockResolvedValueOnce(page(['e3'], { next_cursor: 'C' }))
  list.mockRejectedValueOnce(new Error('down'))
  render(<FeedPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Load older entries' }))
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  expect(cards()).toEqual(['e3'])
  expect(screen.getByRole('button', { name: 'Load older entries' })).toBeEnabled()
})

it('a failed "seen" changes nothing on screen', async () => {
  seen.mockRejectedValue(new Error('down'))
  mockFeed.summary = summary(1)
  render(<FeedPage />)
  await waitFor(() => expect(cards()).toEqual(['e2 New', 'e1']))
  await act(async () => {})
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.queryByRole('button', { name: /new entr/ })).toBeNull()
})

it('entries that arrive while the page is open are one tap away', async () => {
  const { rerender } = render(<FeedPage />)
  await waitFor(() => expect(mockFeed.refresh).toHaveBeenCalled())
  await act(async () => {})
  expect(screen.queryByRole('button', { name: /new entr/ })).toBeNull()
  mockFeed = { ...mockFeed, summary: summary(1) }
  rerender(<FeedPage />)
  list.mockResolvedValue(page(['e3', 'e2', 'e1'], { as_of: 'T2', new_entry_ids: ['e3'] }))
  fireEvent.click(screen.getByRole('button', { name: 'Show 1 new entry' }))
  await waitFor(() => expect(cards()).toEqual(['e3 New', 'e2', 'e1']))
  expect(seen).toHaveBeenLastCalledWith('T2')
  // They may have been far down the page, and the new one is at the top.
  expect(window.scrollTo).toHaveBeenCalledWith(0, 0)
})

it('an entry with new photos says how many, and is one tap away when they arrive', async () => {
  list.mockResolvedValueOnce(page(['e1', 'e2'], { new_entry_ids: ['e1'], new_photo_counts: { e1: 4 } }))
  const { rerender } = render(<FeedPage />)
  await waitFor(() => expect(cards()).toEqual(['e1 New 4 photos', 'e2']))
  await waitFor(() => expect(mockFeed.refresh).toHaveBeenCalled())
  await act(async () => {})
  // Not "1 new entry": they have seen it, only its photos are new.
  mockFeed = { ...mockFeed, summary: { ...summary(1), new_photo_entries: 1 } }
  rerender(<FeedPage />)
  list.mockResolvedValue(page(['e2', 'e1'], { new_entry_ids: ['e2'], new_photo_counts: { e2: 1 } }))
  fireEvent.click(screen.getByRole('button', { name: 'Show what’s new' }))
  await waitFor(() => expect(cards()).toEqual(['e2 New 1 photos', 'e1']))
})

it('newer entries that fail to load say so next to the button', async () => {
  const { rerender } = render(<FeedPage />)
  await waitFor(() => expect(mockFeed.refresh).toHaveBeenCalled())
  await act(async () => {})
  mockFeed = { ...mockFeed, summary: summary(3) }
  rerender(<FeedPage />)
  list.mockRejectedValue(new Error('down'))
  const button = screen.getByRole('button', { name: 'Show 3 new entries' })
  fireEvent.click(button)
  const alert = await screen.findByRole('alert')
  expect(alert.parentElement).toBe(button.parentElement)
  expect(alert.parentElement).not.toContainElement(screen.getAllByRole('article')[0])
  expect(cards()).toEqual(['e2 New', 'e1'])
  expect(window.scrollTo).not.toHaveBeenCalled()
})

it('says so when the Feed cannot be loaded, and tries again', async () => {
  list.mockRejectedValueOnce(new Error('down'))
  render(<FeedPage />)
  expect(await screen.findByRole('alert')).toHaveTextContent('The Feed could not be loaded.')
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  await waitFor(() => expect(cards()).toEqual(['e2 New', 'e1']))
  expect(screen.queryByRole('alert')).toBeNull()
})

describe('on this day', () => {
  const memory = {
    id: 'm1', diary_id: 'd1', diary_name: 'Nora’s Diary', entry_date: '2025-12-22', entry_end_date: null,
    title: 'First snow', photo_id: null, years_ago: 1,
  }

  it('sits above the entries and names the diary', async () => {
    onThisDay.mockResolvedValue({ kind: 'years', memories: [memory] })
    render(<FeedPage />)
    const link = await screen.findByRole('link', { name: 'First snow 1 year ago · Nora’s Diary' })
    expect(link).toHaveAttribute('href', '/entries/m1')
    const first = screen.getAllByRole('article')[0]
    expect(link.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('failing or empty leaves the Feed as it is', async () => {
    localStorage.setItem('last-looked-told', '1') // the other box on this page, already answered
    onThisDay.mockRejectedValue(new Error('down'))
    render(<FeedPage />)
    await waitFor(() => expect(cards()).toEqual(['e2 New', 'e1']))
    await act(async () => {})
    expect(screen.queryByRole('region')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('nothing to show', () => {
  const none = () => list.mockResolvedValue(page([], { has_shared_diaries: false }))

  it('shared, but nothing published yet', async () => {
    list.mockResolvedValue(page([]))
    render(<FeedPage />)
    expect(await screen.findByText('No entries yet. New ones will show up here.')).toBeInTheDocument()
  })

  it('nothing shared: says how sharing works, and offers to share the one diary', async () => {
    none()
    mockFeed.summary = summary(0, [{ id: 'd1', name: 'Nora’s Diary' }])
    render(<FeedPage />)
    expect(await screen.findByText('Diaries shared with you show up here')).toBeInTheDocument()
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'They open their diary, tap Share and enter your email.',
      'They send you the link it makes.',
      'You open the link and sign in. That’s it.',
    ])
    expect(screen.getByText('It’s private: only people the owner invites can see a diary.')).toBeInTheDocument()
    expect(screen.getByText('Want family to see yours?')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Share Nora’s Diary' })).toHaveAttribute('href', '/diaries/d1/sharing')
  })

  it('several diaries: pick one on the diaries page', async () => {
    none()
    mockFeed.summary = summary(0, [{ id: 'd1', name: 'A' }, { id: 'd2', name: 'B' }])
    render(<FeedPage />)
    expect(await screen.findByRole('link', { name: 'Share one of your diaries' })).toHaveAttribute('href', '/diaries')
  })

  it('no diary of their own: no button', async () => {
    none()
    render(<FeedPage />)
    await screen.findByText('Diaries shared with you show up here')
    expect(screen.queryByText('Want family to see yours?')).toBeNull()
    expect(screen.queryByRole('link')).toBeNull()
  })
})

it('signed out goes to sign in', async () => {
  mockAuth = { user: null, loading: false }
  render(<FeedPage />)
  await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/login'))
  expect(list).not.toHaveBeenCalled()
  expect(onThisDay).not.toHaveBeenCalled()
})

it('back on the page, an entry that is private now is gone, and nothing else moves', async () => {
  render(<FeedPage />)
  await waitFor(() => expect(cards()).toEqual(['e2 New', 'e1']))
  ;(api.feed.newest as jest.Mock).mockResolvedValue(page(['e3', 'e2']))
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')) })
  expect(cards()).toEqual(['e2 New'])
  expect(seen).toHaveBeenCalledTimes(1)
})

it('has the banner of your own entry that is about to be shared (row 169)', async () => {
  ;(api.selfShares.list as jest.Mock).mockResolvedValue({
    entries: [{ entry_id: 'e7', title: 'Zoo', diary_id: 'd1', diary_name: 'Nora', shares_at: null, people: 2 }],
  })
  render(<FeedPage />)
  expect(await screen.findByRole('region', { name: 'About to be shared' })).toHaveTextContent("'Zoo' in Nora will be shared")
})

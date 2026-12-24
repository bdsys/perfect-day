import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import PhotoInboxPage from '../page'
import { api } from '@/lib/api'

/** Row 126: both kinds in one list. Each kind's own card is in the two files beside this one. */

const mockReplace = jest.fn()
const mockRefresh = jest.fn().mockResolvedValue(null)
let mockSearch = new URLSearchParams()
let mockUser: { id: string } | null
jest.mock('next/navigation', () => {
  const router = { replace: (...a: unknown[]) => mockReplace(...a), push: jest.fn() }
  return { useRouter: () => router, useSearchParams: () => mockSearch }
})
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: mockUser, loading: false }) }))
jest.mock('@/lib/feed-summary', () => ({ useFeedSummary: () => ({ refresh: mockRefresh }) }))
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null }))
jest.mock('@/components/PhotoThumbnail', () => ({
  PhotoThumbnail: ({ photoId }: { photoId: string }) => <span>thumb {photoId}</span>,
}))
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      photoInbox: { list: jest.fn() },
      receivedPhotos: { remove: jest.fn(), add: jest.fn() },
      guestPhotos: { image: jest.fn(), remove: jest.fn(), add: jest.fn() },
      diaries: { list: jest.fn() },
      entries: { list: jest.fn() },
    },
  }
})
const list = api.photoInbox.list as jest.Mock

const sent = (id: string, over = {}) => ({
  kind: 'sent', id, status: 'ready', from_name: 'Sam', received_at: '2026-12-04T10:00:00Z',
  photo_id: `ph-${id}`, taken_at: null, ...over,
})
const guest = (id: string, over = {}) => ({
  kind: 'guest', id, diary_id: 'd1', sender_name: 'Aunt Jo', source_kind: 'party', source_title: 'Pool party',
  source_day: null, taken_at: null, suggested_date: '2026-03-14', created_at: '2026-03-15T01:00:00Z',
  delete_after: '2026-04-14', ...over,
})
const inbox = (photos: unknown[], processing = 0) => ({
  photos, processing, diaries: [{ id: 'd1', name: 'Emma', read_only: false, plan_name: 'Family' }],
})

beforeEach(() => {
  jest.clearAllMocks()
  mockUser = { id: 'u1' }
  mockSearch = new URLSearchParams()
  jest.spyOn(window, 'confirm').mockReturnValue(true)
  ;(api.diaries.list as jest.Mock).mockResolvedValue([])
  ;(api.guestPhotos.image as jest.Mock).mockRejectedValue(new Error('no picture here'))
})
afterEach(() => jest.useRealTimers())

it('shows both kinds together, in the order the server gives', async () => {
  list.mockResolvedValue(inbox([guest('g1'), sent('r1')]))
  render(<PhotoInboxPage />)
  const cards = await screen.findAllByRole('article')
  expect(cards).toHaveLength(2)
  expect(cards[0]).toHaveTextContent('From Aunt Jo')
  expect(cards[0]).toHaveTextContent('For Emma')
  expect(cards[1]).toHaveTextContent('From Sam')
  expect(cards[1]).toHaveTextContent('Sent to you')
  expect(list).toHaveBeenCalledWith(undefined)
})

it('the header count is asked for again after each photo is dealt with', async () => {
  list.mockResolvedValue(inbox([guest('g1'), sent('r1')]))
  ;(api.guestPhotos.remove as jest.Mock).mockResolvedValue(undefined)
  render(<PhotoInboxPage />)
  const cards = await screen.findAllByRole('article')
  await waitFor(() => expect(mockRefresh).toHaveBeenCalledTimes(1))
  fireEvent.click(within(cards[0]).getByRole('button', { name: 'Delete' }))
  await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(1))
  expect(mockRefresh).toHaveBeenCalledTimes(2)
})

it('shows 30 at a time', async () => {
  list.mockResolvedValue(inbox(Array.from({ length: 65 }, (_, i) => sent(`r${i}`))))
  render(<PhotoInboxPage />)
  expect(await screen.findAllByRole('article')).toHaveLength(30)
  fireEvent.click(screen.getByRole('button', { name: 'Show more' }))
  expect(screen.getAllByRole('article')).toHaveLength(60)
  fireEvent.click(screen.getByRole('button', { name: 'Show more' }))
  expect(screen.getAllByRole('article')).toHaveLength(65)
  expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull()
})

it('photos being prepared arrive by themselves, and a filed one does not come back', async () => {
  jest.useFakeTimers()
  list.mockResolvedValue(inbox([sent('r1')], 1))
  ;(api.receivedPhotos.remove as jest.Mock).mockResolvedValue(undefined)
  render(<PhotoInboxPage />)
  expect(await screen.findByText('1 more is getting ready.')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
  await waitFor(() => expect(screen.queryByText('thumb ph-r1')).toBeNull())
  // An answer from before the delete still has it.
  list.mockResolvedValue(inbox([guest('g1'), sent('r1')]))
  await act(async () => { await jest.advanceTimersByTimeAsync(10_000) })
  expect(screen.getByText('From Aunt Jo')).toBeInTheDocument()
  expect(screen.queryByText('thumb ph-r1')).toBeNull()
  expect(screen.queryByText(/getting ready/)).toBeNull()
})

it('signed out, sign in and come back to the same view', async () => {
  mockUser = null
  mockSearch = new URLSearchParams('diary=d1')
  render(<PhotoInboxPage />)
  await waitFor(() =>
    expect(mockReplace).toHaveBeenCalledWith(`/login?next=${encodeURIComponent('/photo-inbox?diary=d1')}`))
  expect(list).not.toHaveBeenCalled()
})

it('says when it cannot be loaded', async () => {
  list.mockRejectedValue(new Error('down'))
  render(<PhotoInboxPage />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to load the photos.')
  expect(screen.queryByText(/No photos are waiting/)).toBeNull()
})

import { act, render, screen, fireEvent, waitFor } from '@testing-library/react'
import PhotoInboxPage from '../page'
import { api } from '@/lib/api'
import { showPhotoInbox } from '@/lib/talk'

const mockReplace = jest.fn()
let mockSearch = new URLSearchParams()
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: jest.fn() }),
  useSearchParams: () => mockSearch,
}))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: { id: 'u1' }, loading: false }) }))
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
      diaries: { list: jest.fn() },
      entries: { list: jest.fn() },
      photos: { get: jest.fn() },
    },
  }
})

const listInbox = api.photoInbox.list as jest.Mock
const waiting = (photos: unknown[]) => listInbox.mockResolvedValue({ photos, processing: 0, diaries: [] })
const removeReceived = api.receivedPhotos.remove as jest.Mock
const addReceived = api.receivedPhotos.add as jest.Mock
const listDiaries = api.diaries.list as jest.Mock
const listEntries = api.entries.list as jest.Mock

const ready = (id: string, over = {}) => ({
  kind: 'sent', id, status: 'ready', from_name: 'Andrew', received_at: '2026-12-04T10:00:00Z',
  photo_id: `ph-${id}`, taken_at: '2026-12-01T10:00:00Z', ...over,
})

beforeEach(() => {
  jest.clearAllMocks()
  mockSearch = new URLSearchParams()
  jest.spyOn(window, 'confirm').mockReturnValue(true)
  listDiaries.mockResolvedValue([
    { id: 'd1', name: 'Emma', role: 'owner' },
    { id: 'd2', name: 'Read only', role: 'viewer' },
  ])
  listEntries.mockResolvedValue([{ id: 'e1', title: 'Park day' }])
})

describe('Photo inbox: photos other parents sent', () => {
  it('is titled Photo inbox', async () => {
    waiting([])
    render(<PhotoInboxPage />)
    expect(await screen.findByRole('heading', { name: 'Photo inbox' })).toBeInTheDocument()
  })

  it('looks again when the bell leads here while it is on screen', async () => {
    waiting([])
    render(<PhotoInboxPage />)
    await screen.findByText(/No photos are waiting/)
    waiting([ready('r1')])
    act(() => showPhotoInbox())
    expect(await screen.findByText('thumb ph-r1')).toBeInTheDocument()
  })

  it('a sent photo is the account\'s, and stays until it is filed', async () => {
    waiting([ready('r1')])
    render(<PhotoInboxPage />)
    const card = await screen.findByRole('article')
    expect(card).toHaveTextContent('Sent to you')
    expect(card).toHaveTextContent('Stays here until you add or delete it')
  })

  it('lists_and_deletes', async () => {
    waiting([ready('r1'), ready('r2', { from_name: 'Kim' })])
    removeReceived.mockResolvedValue(undefined)
    render(<PhotoInboxPage />)
    expect(await screen.findByText('thumb ph-r1')).toBeInTheDocument()
    expect(screen.getByText('From Andrew')).toBeInTheDocument()
    expect(screen.getByText('From Kim')).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: 'Delete' })[0])
    await waitFor(() => expect(removeReceived).toHaveBeenCalledWith('r1'))
    await waitFor(() => expect(screen.queryByText('thumb ph-r1')).toBeNull())
  })

  it('empty_box_says_so', async () => {
    waiting([])
    render(<PhotoInboxPage />)
    expect(await screen.findByText('No photos are waiting. Photos from guests and other parents show up here.')).toBeInTheDocument()
  })

  it('processing_shows_getting_ready', async () => {
    waiting([ready('r1', { status: 'processing', photo_id: null })])
    render(<PhotoInboxPage />)
    expect(await screen.findByText('Getting ready…')).toBeInTheDocument()
  })

  it('a_partial_claim_says_what_arrived', async () => {
    mockSearch = new URLSearchParams('got=2&of=3')
    waiting([])
    render(<PhotoInboxPage />)
    expect(await screen.findByText('2 of 3 photos; the sender removed 1.')).toBeInTheDocument()
  })

  it('add_to_a_diary_sends_entry_or_date', async () => {
    waiting([ready('r1')])
    addReceived.mockResolvedValue({ entry_id: 'e1', photo_id: 'x' })
    render(<PhotoInboxPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to a diary' }))
    // Only diaries the person can add to are offered.
    const picker = await screen.findByLabelText('Diary')
    expect(screen.queryByRole('option', { name: 'Read only' })).toBeNull()
    expect(picker).toHaveValue('d1')
    fireEvent.click(await screen.findByRole('button', { name: 'Park day' }))
    await waitFor(() => expect(addReceived).toHaveBeenCalledWith('r1', { diary_id: 'd1', entry_id: 'e1' }))
    await waitFor(() => expect(screen.queryByText('thumb ph-r1')).toBeNull())
  })

  it('add_to_a_new_entry_for_the_day', async () => {
    waiting([ready('r1')])
    addReceived.mockResolvedValue({ entry_id: 'e9', photo_id: 'x' })
    render(<PhotoInboxPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to a diary' }))
    fireEvent.click(await screen.findByRole('button', { name: /New entry on/ }))
    await waitFor(() => expect(addReceived).toHaveBeenCalledWith('r1', { diary_id: 'd1', entry_date: '2026-12-01' }))
  })

  it('an evening photo is on its own day, not on the next one it already was in UTC', async () => {
    waiting([ready('r1', { taken_at: '2026-12-02T03:30:00Z' })]) // 7:30 pm on the 1st in this zone
    addReceived.mockResolvedValue({ entry_id: 'e9', photo_id: 'x' })
    render(<PhotoInboxPage />)
    expect(await screen.findByText('Taken Tue 1 Dec')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add to a diary' }))
    fireEvent.click(await screen.findByRole('button', { name: 'New entry on Tue 1 Dec' }))
    await waitFor(() => expect(addReceived).toHaveBeenCalledWith('r1', { diary_id: 'd1', entry_date: '2026-12-01' }))
  })

  it('no_diary_to_add_to_says_so', async () => {
    listDiaries.mockResolvedValue([])
    waiting([ready('r1')])
    render(<PhotoInboxPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to a diary' }))
    expect(await screen.findByText('Make a diary first, then add this photo to it.')).toBeInTheDocument()
  })
})

import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import PhotoInboxPage from '../page'
import { api, ApiError } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      diaries: { list: jest.fn() },
      entries: { list: jest.fn(), get: jest.fn() },
      photoInbox: { list: jest.fn() },
      guestPhotos: { image: jest.fn(), add: jest.fn(), remove: jest.fn() },
    },
  }
})
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1', email: 'a@b.com' }, loading: false }
  return { useAuth: () => value }
})
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null }))
let mockSearch = new URLSearchParams()
jest.mock('next/navigation', () => {
  const router = { push: jest.fn(), replace: jest.fn() }
  return { useRouter: () => router, useSearchParams: () => mockSearch }
})

const GP = {
  kind: 'guest', diary_id: 'diary-1',
  id: 'g1', sender_name: 'Aunt Jo', source_kind: 'party', source_title: 'Pool party', source_day: null,
  taken_at: '2026-03-14T18:00:00Z', suggested_date: '2026-03-14', created_at: '2026-03-15T01:00:00Z', delete_after: '2026-04-14',
}
const DIARY = { id: 'diary-1', name: 'Emma diary', read_only: false, plan_name: 'Free' }
const waiting = (photos: unknown[], processing = 0, diary = DIARY) =>
  (api.photoInbox.list as jest.Mock).mockResolvedValue({ photos, processing, diaries: [diary] })
const ENTRY = { id: 'e1', title: 'Pool day', entry_date: '2026-03-14' }

beforeEach(() => {
  jest.resetAllMocks()
  mockSearch = new URLSearchParams()
  waiting([GP])
  ;(api.diaries.list as jest.Mock).mockResolvedValue([])
  ;(api.guestPhotos.image as jest.Mock).mockResolvedValue(new Blob(['x'], { type: 'image/jpeg' }))
  ;(api.entries.get as jest.Mock).mockResolvedValue({ ...ENTRY, status: 'published' })
  ;(api.entries.list as jest.Mock).mockResolvedValue([ENTRY, { id: 'e2', title: null, entry_date: '2026-03-14' }])
})

function card() {
  return screen.findByRole('article')
}

describe('Photo inbox: photos from guests', () => {
  it('review_card_shows_sender_source_and_delete_date', async () => {
    render(<PhotoInboxPage />)
    const c = await card()
    expect(c).toHaveTextContent('From Aunt Jo')
    expect(c).toHaveTextContent('For Emma diary')
    expect(c).toHaveTextContent('Pool party')
    expect(c).toHaveTextContent('Taken Sat 14 Mar')
    expect(c).toHaveTextContent('Deleted Tue 14 Apr unless you add it')
    expect(api.guestPhotos.image).toHaveBeenCalledWith('g1', 'thumb')
  })

  it('shows a request photo as Asked for {day}', async () => {
    waiting([{ ...GP, source_kind: 'photo_request', source_title: null, source_day: '2026-03-10', taken_at: null }])
    render(<PhotoInboxPage />)
    const c = await card()
    expect(c).toHaveTextContent('Asked for Tue 10 Mar')
    expect(c).not.toHaveTextContent('Taken')
  })

  it('deleted_invitation_label', async () => {
    waiting([{ ...GP, source_title: null }])
    render(<PhotoInboxPage />)
    expect(await card()).toHaveTextContent('From a deleted invitation')
  })

  it('says when nothing is waiting, and counts processing ones', async () => {
    waiting([], 2)
    render(<PhotoInboxPage />)
    expect(await screen.findByText(/^No photos are waiting\./)).toBeInTheDocument()
    expect(screen.getByText('2 more are getting ready.')).toBeInTheDocument()
  })

  it('add_lists_entries_on_suggested_day_and_new_entry_option', async () => {
    render(<PhotoInboxPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    expect(await screen.findByRole('button', { name: 'Pool day' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Untitled entry' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New entry on Sat 14 Mar' })).toBeInTheDocument()
    expect(api.entries.list).toHaveBeenCalledWith('diary-1', { from: '2026-03-14', to: '2026-03-14' })
  })

  it('adds to an existing entry and removes the card', async () => {
    ;(api.guestPhotos.add as jest.Mock).mockResolvedValue({ entry_id: 'e1', photo_id: 'p1' })
    render(<PhotoInboxPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Pool day' }))
    await waitFor(() => expect(api.guestPhotos.add).toHaveBeenCalledWith('g1', { entry_id: 'e1' }))
    await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument())
  })

  it('adds as a new entry on the day', async () => {
    ;(api.guestPhotos.add as jest.Mock).mockResolvedValue({ entry_id: 'e9', photo_id: 'p1' })
    render(<PhotoInboxPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    fireEvent.click(await screen.findByRole('button', { name: 'New entry on Sat 14 Mar' }))
    await waitFor(() => expect(api.guestPhotos.add).toHaveBeenCalledWith('g1', { entry_date: '2026-03-14' }))
  })

  it('changing_day_reloads_entries', async () => {
    render(<PhotoInboxPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    await screen.findByRole('button', { name: 'Pool day' })
    ;(api.entries.list as jest.Mock).mockResolvedValue([{ id: 'e3', title: 'Park', entry_date: '2026-03-15' }])
    fireEvent.change(screen.getByLabelText('Day'), { target: { value: '2026-03-15' } })
    expect(await screen.findByRole('button', { name: 'Park' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Pool day' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New entry on Sun 15 Mar' })).toBeInTheDocument()
    expect(api.entries.list).toHaveBeenLastCalledWith('diary-1', { from: '2026-03-15', to: '2026-03-15' })
  })

  it('free_photo_limit_error_shown_on_add', async () => {
    ;(api.guestPhotos.add as jest.Mock).mockRejectedValue(new ApiError(403, 'tier_limit', 'tier_limit', { source: 'photo' }))
    render(<PhotoInboxPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Pool day' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Free plan: 1 photo per entry.')
    expect(screen.getByRole('article')).toBeInTheDocument()
  })

  it('read-only diary refusal shows the read-only message', async () => {
    ;(api.guestPhotos.add as jest.Mock).mockRejectedValue(new ApiError(403, 'tier_limit', 'tier_limit', { source: 'diary_read_only' }))
    render(<PhotoInboxPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Pool day' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This diary is read-only on the Free plan.')
  })

  it('delete_asks_first', async () => {
    ;(api.guestPhotos.remove as jest.Mock).mockResolvedValue(undefined)
    const confirm = jest.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    render(<PhotoInboxPage />)
    const del = await screen.findByRole('button', { name: 'Delete' })
    fireEvent.click(del)
    expect(api.guestPhotos.remove).not.toHaveBeenCalled()
    fireEvent.click(del)
    expect(confirm).toHaveBeenLastCalledWith("Delete this photo? It can't be brought back.")
    await waitFor(() => expect(api.guestPhotos.remove).toHaveBeenCalledWith('g1'))
    await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument())
  })

  it('a read-only diary says so, and its photo can only be deleted', async () => {
    waiting([GP], 0, { ...DIARY, read_only: true })
    render(<PhotoInboxPage />)
    const c = await card()
    expect(screen.getByText(/^Emma diary: This diary is read-only on the Free plan\./)).toBeInTheDocument()
    expect(within(c).getByRole('button', { name: 'Add to diary' })).toBeDisabled()
    expect(within(c).getByRole('button', { name: 'Delete' })).toBeEnabled()
  })

  it('one_diary_only, from its banner, with a way back to everything', async () => {
    mockSearch = new URLSearchParams('diary=diary-1')
    render(<PhotoInboxPage />)
    await card()
    expect(api.photoInbox.list).toHaveBeenCalledWith('diary-1')
    expect(screen.getByText(/Only photos for Emma diary\./)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Show all photos' })).toHaveAttribute('href', '/photo-inbox')
  })

  it.each([
    [403, 'forbidden', "You can't review photos on this diary."],
    [404, 'not_found', "This diary isn't available any more."],
    [500, 'internal', 'Failed to load the photos.'],
  ])('one diary refused with %i says so, and offers the rest', async (status, code, copy) => {
    mockSearch = new URLSearchParams('diary=diary-1')
    ;(api.photoInbox.list as jest.Mock).mockRejectedValue(new ApiError(status, code, code))
    render(<PhotoInboxPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent(copy)
    expect(screen.getByRole('link', { name: 'Show all photos' })).toBeInTheDocument()
    expect(screen.queryByRole('article')).not.toBeInTheDocument()
  })
})

it('shows the story of an entry that shares itself now that it has a photo (row 169)', async () => {
  ;(api.guestPhotos.add as jest.Mock).mockResolvedValue({ entry_id: 'e1', photo_id: 'p1' })
  ;(api.entries.get as jest.Mock).mockResolvedValue({
    ...ENTRY, status: 'draft', body_markdown: 'We swam.',
    self_share: { state: 'scheduled', reason: null, shares_at: null, people: 2 },
  })
  render(<PhotoInboxPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Pool day' }))
  const box = await screen.findByRole('region', { name: 'Pool day' })
  expect(box).toHaveTextContent('We swam.')
  expect(box).toHaveTextContent('Shares itself with 2 people in about 24 hours')
  fireEvent.click(within(box).getByRole('button', { name: 'Close' }))
  expect(screen.queryByRole('region', { name: 'Pool day' })).toBeNull()
})

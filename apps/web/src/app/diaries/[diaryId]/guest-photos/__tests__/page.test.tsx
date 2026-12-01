import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import GuestPhotosPage from '../page'
import { api, ApiError } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      diaries: { get: jest.fn() },
      entries: { list: jest.fn() },
      guestPhotos: { list: jest.fn(), image: jest.fn(), add: jest.fn(), remove: jest.fn() },
    },
  }
})
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1', email: 'a@b.com' }, loading: false }
  return { useAuth: () => value }
})
jest.mock('next/navigation', () => {
  const router = { push: jest.fn(), replace: jest.fn() }
  return { useRouter: () => router, useParams: () => ({ diaryId: 'diary-1' }) }
})

const GP = {
  id: 'g1', sender_name: 'Aunt Jo', source_kind: 'party', source_title: 'Pool party', source_day: null,
  taken_at: '2026-03-14T18:00:00Z', suggested_date: '2026-03-14', created_at: '2026-03-15T01:00:00Z', delete_after: '2026-04-14',
}
const ENTRY = { id: 'e1', title: 'Pool day', entry_date: '2026-03-14' }

beforeEach(() => {
  jest.resetAllMocks()
  ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role: 'owner', plan: { read_only: false, plan_name: 'Free', resets_on: '2026-12-01' } })
  ;(api.guestPhotos.list as jest.Mock).mockResolvedValue({ photos: [GP], processing: 0 })
  ;(api.guestPhotos.image as jest.Mock).mockResolvedValue(new Blob(['x'], { type: 'image/jpeg' }))
  ;(api.entries.list as jest.Mock).mockResolvedValue([ENTRY, { id: 'e2', title: null, entry_date: '2026-03-14' }])
})

function card() {
  return screen.findByRole('article')
}

describe('GuestPhotosPage', () => {
  it('review_card_shows_sender_source_and_delete_date', async () => {
    render(<GuestPhotosPage />)
    const c = await card()
    expect(c).toHaveTextContent('Aunt Jo')
    expect(c).toHaveTextContent('Pool party')
    expect(c).toHaveTextContent('Taken Sat 14 Mar')
    expect(c).toHaveTextContent('Deleted Tue 14 Apr unless you add it')
    expect(api.guestPhotos.image).toHaveBeenCalledWith('g1', 'thumb')
  })

  it('shows a request photo as Asked for {day}', async () => {
    ;(api.guestPhotos.list as jest.Mock).mockResolvedValue({
      photos: [{ ...GP, source_kind: 'photo_request', source_title: null, source_day: '2026-03-10', taken_at: null }], processing: 0,
    })
    render(<GuestPhotosPage />)
    const c = await card()
    expect(c).toHaveTextContent('Asked for Tue 10 Mar')
    expect(c).not.toHaveTextContent('Taken')
  })

  it('deleted_invitation_label', async () => {
    ;(api.guestPhotos.list as jest.Mock).mockResolvedValue({ photos: [{ ...GP, source_title: null }], processing: 0 })
    render(<GuestPhotosPage />)
    expect(await card()).toHaveTextContent('From a deleted invitation')
  })

  it('says when nothing is waiting, and counts processing ones', async () => {
    ;(api.guestPhotos.list as jest.Mock).mockResolvedValue({ photos: [], processing: 2 })
    render(<GuestPhotosPage />)
    expect(await screen.findByText('No photos are waiting.')).toBeInTheDocument()
    expect(screen.getByText('2 more are getting ready.')).toBeInTheDocument()
  })

  it('add_lists_entries_on_suggested_day_and_new_entry_option', async () => {
    render(<GuestPhotosPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    expect(await screen.findByRole('button', { name: 'Pool day' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Untitled entry' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New entry on Sat 14 Mar' })).toBeInTheDocument()
    expect(api.entries.list).toHaveBeenCalledWith('diary-1', { from: '2026-03-14', to: '2026-03-14' })
  })

  it('adds to an existing entry and removes the card', async () => {
    ;(api.guestPhotos.add as jest.Mock).mockResolvedValue({ entry_id: 'e1', photo_id: 'p1' })
    render(<GuestPhotosPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Pool day' }))
    await waitFor(() => expect(api.guestPhotos.add).toHaveBeenCalledWith('g1', { entry_id: 'e1' }))
    await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument())
  })

  it('adds as a new entry on the day', async () => {
    ;(api.guestPhotos.add as jest.Mock).mockResolvedValue({ entry_id: 'e9', photo_id: 'p1' })
    render(<GuestPhotosPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    fireEvent.click(await screen.findByRole('button', { name: 'New entry on Sat 14 Mar' }))
    await waitFor(() => expect(api.guestPhotos.add).toHaveBeenCalledWith('g1', { entry_date: '2026-03-14' }))
  })

  it('changing_day_reloads_entries', async () => {
    render(<GuestPhotosPage />)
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
    render(<GuestPhotosPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Pool day' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Free plan: 1 photo per entry.')
    expect(screen.getByRole('article')).toBeInTheDocument()
  })

  it('read-only diary refusal shows the read-only message', async () => {
    ;(api.guestPhotos.add as jest.Mock).mockRejectedValue(new ApiError(403, 'tier_limit', 'tier_limit', { source: 'diary_read_only' }))
    render(<GuestPhotosPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add to diary' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Pool day' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This diary is read-only on the Free plan.')
  })

  it('delete_asks_first', async () => {
    ;(api.guestPhotos.remove as jest.Mock).mockResolvedValue(undefined)
    const confirm = jest.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    render(<GuestPhotosPage />)
    const del = await screen.findByRole('button', { name: 'Delete' })
    fireEvent.click(del)
    expect(api.guestPhotos.remove).not.toHaveBeenCalled()
    fireEvent.click(del)
    expect(confirm).toHaveBeenLastCalledWith("Delete this photo? It can't be brought back.")
    await waitFor(() => expect(api.guestPhotos.remove).toHaveBeenCalledWith('g1'))
    await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument())
  })

  it('viewers see nothing', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role: 'viewer', plan: null })
    render(<GuestPhotosPage />)
    expect(await screen.findByText("You can't review photos on this diary.")).toBeInTheDocument()
    expect(api.guestPhotos.list).not.toHaveBeenCalled()
    expect(within(document.body).queryByRole('article')).not.toBeInTheDocument()
  })
})

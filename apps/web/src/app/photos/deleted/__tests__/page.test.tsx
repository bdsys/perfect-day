import { act, fireEvent, render, screen } from '@testing-library/react'
import DeletedPhotosPage from '../page'
import { api, ApiError, type DeletedPhoto } from '@/lib/api'

jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null }))
const mockReplace = jest.fn()
const mockRouter = { replace: mockReplace }
let mockUser: { id: string } | null = { id: 'u1' }
jest.mock('next/navigation', () => ({ useRouter: () => mockRouter }))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: mockUser, loading: false }) }))
jest.mock('@/components/PhotoThumbnail', () => ({
  PhotoThumbnail: ({ photoId, deleted }: { photoId: string; deleted?: boolean }) => <span data-testid={`${deleted ? 'deleted' : 'live'}-${photoId}`} />,
}))
jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { photoLibrary: { deleted: jest.fn(), restore: jest.fn() } },
}))
const list = api.photoLibrary.deleted as jest.Mock
const restore = api.photoLibrary.restore as jest.Mock

const DAY = 86_400_000
const photo = (id: string, deletedDaysAgo: number): DeletedPhoto => ({
  id, mime_type: 'image/jpeg', bytes: 1, taken_at: null, lat: null, lon: null, source: 'upload', finalized_at: '', created_at: '',
  deleted_at: new Date(Date.now() - deletedDaysAgo * DAY).toISOString(),
  erases_at: new Date(Date.now() + (30 - deletedDaysAgo) * DAY - 1000).toISOString(), has_thumbnail: true,
})
const nothing = { restored: 0, already_there: 0, gone: 0, left_off: 0 }
const show = async () => { render(<DeletedPhotosPage />); await act(async () => {}) }
const tap = (id: string) => act(async () => { fireEvent.click(screen.getByTestId(`deleted-${id}`)) })
const press = (name: string | RegExp) => act(async () => { fireEvent.click(screen.getByRole('button', { name })) })

beforeEach(() => {
  jest.resetAllMocks()
  mockUser = { id: 'u1' }
  list.mockResolvedValue([photo('new', 0), photo('new2', 0), photo('old', 29.5)])
  restore.mockResolvedValue({ ...nothing, restored: 1 })
})

it('by the day they were deleted, with how long they have left', async () => {
  await show()
  const names = screen.getAllByRole('group').map((g) => g.getAttribute('aria-label'))
  expect(names).toEqual([expect.stringMatching(/^Deleted .* · Erased in 30 days$/), expect.stringMatching(/ · Erased within a day$/)])
})

it('restores the ticked ones, and loads the rest again', async () => {
  await show()
  expect(screen.queryByRole('button', { name: /^Restore/ })).toBeNull()
  await tap('old')
  await tap('new')
  list.mockResolvedValue([photo('new2', 0)])
  await press('Restore 2 photos')
  expect(restore).toHaveBeenCalledWith(['new', 'old'])
  expect(screen.getAllByTestId(/^deleted-/)).toHaveLength(1)
})

it.each([
  [{ restored: 1 }, 'Restored 1 photo.'],
  [{ restored: 5, left_off: 1 }, 'Restored 5 photos. 1 is not back on an entry it was on: the entry is full, or you can’t edit it any more.'],
  [{ restored: 5, left_off: 2 }, 'Restored 5 photos. 2 are not back on an entry they were on: the entry is full, or you can’t edit it any more.'],
  [{ already_there: 1 }, '1 photo was already in your library, so nothing changed for it.'],
  [{ restored: 1, already_there: 2 }, 'Restored 1 photo. 2 photos were already in your library, so nothing changed for them.'],
  [{ gone: 1 }, '1 photo was already erased for good.'],
])('%j: %s', async (answer, said) => {
  restore.mockResolvedValue({ ...nothing, ...answer })
  await show()
  await tap('new')
  await press('Restore photo')
  expect(screen.getByRole('status')).toHaveTextContent(said)
  expect(screen.getByRole('status').closest('.photo-add-bar')).not.toBeNull()
})

it('without room nothing is restored, and it says why', async () => {
  restore.mockRejectedValue(new ApiError(403, 'tier_limit', 'tier_limit', { source: 'storage' }))
  await show()
  await tap('new')
  await press('Restore photo')
  expect(screen.getByRole('alert')).toHaveTextContent(/Nothing was restored\. .*full/)
  expect(screen.getAllByTestId(/^deleted-/)).toHaveLength(3)
})

it('nothing there', async () => {
  list.mockResolvedValue([])
  await show()
  expect(screen.getByText('Nothing here. A deleted photo stays here for 30 days.')).toBeInTheDocument()
})

it('a list that didn’t load is not an empty one', async () => {
  list.mockRejectedValue(new Error('offline'))
  await show()
  expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t load them. Reload the page to try again.')
  expect(screen.queryByText(/Nothing here/)).toBeNull()
})

it('signed out: to sign-in, and back here after', async () => {
  mockUser = null
  await show()
  expect(mockReplace).toHaveBeenCalledWith('/login?next=%2Fphotos%2Fdeleted')
  expect(list).not.toHaveBeenCalled()
})

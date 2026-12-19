import { render, waitFor } from '@testing-library/react'
import Home from '../page'

const replace = jest.fn()
let mockAuth: { user: { id: string } | null; loading: boolean }
const refresh = jest.fn()
jest.mock('next/navigation', () => ({ useRouter: () => mockRouter }))
const mockRouter = { replace }
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))
jest.mock('@/lib/feed-summary', () => ({ useFeedSummary: () => ({ refresh: mockRefresh }) }))
const mockRefresh = refresh

beforeEach(() => {
  replace.mockClear()
  refresh.mockReset()
  mockAuth = { user: { id: 'u1' }, loading: false }
})

it.each(['/feed', '/diaries'])('lands on %s when the server says so', async (home) => {
  refresh.mockResolvedValue({ new_entries: 0, home, own_diaries: [] })
  render(<Home />)
  await waitFor(() => expect(replace).toHaveBeenCalledWith(home))
  expect(replace).toHaveBeenCalledTimes(1)
})

it('lands on the diaries when the server cannot say', async () => {
  refresh.mockResolvedValue(null)
  render(<Home />)
  await waitFor(() => expect(replace).toHaveBeenCalledWith('/diaries'))
})

it('signed out goes to sign in, without asking', async () => {
  mockAuth = { user: null, loading: false }
  render(<Home />)
  await waitFor(() => expect(replace).toHaveBeenCalledWith('/login'))
  expect(refresh).not.toHaveBeenCalled()
})

it('waits while it finds out who is signed in', () => {
  mockAuth = { user: null, loading: true }
  render(<Home />)
  expect(replace).not.toHaveBeenCalled()
})

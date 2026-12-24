import { act, render, screen, waitFor } from '@testing-library/react'
import { renderToStaticMarkup } from 'react-dom/server'
import Home, { metadata } from '../page'
import { LANDING_WAIT_MS } from '@/components/HomeGate'
import { SIGNED_IN_ATTR, SIGNED_IN_KEY } from '@/lib/signedInMark'

const replace = jest.fn()
let mockAuth: { user: { id: string } | null; loading: boolean }
const refresh = jest.fn()
jest.mock('next/navigation', () => ({ useRouter: () => mockRouter }))
const mockRouter = { replace }
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))
jest.mock('@/lib/feed-summary', () => ({ useFeedSummary: () => ({ refresh: mockRefresh }) }))
const mockRefresh = refresh
const headline = () => screen.queryByRole('heading', { level: 1 })

beforeEach(() => {
  replace.mockClear()
  refresh.mockReset()
  localStorage.clear()
  document.documentElement.removeAttribute(SIGNED_IN_ATTR)
  mockAuth = { user: { id: 'u1' }, loading: false }
})

it.each(['/feed', '/diaries'])('lands on %s when the server says so', async (home) => {
  refresh.mockResolvedValue({ new_entries: 0, home, own_diaries: [] })
  render(<Home />)
  await waitFor(() => expect(replace).toHaveBeenCalledWith(home))
  expect(replace).toHaveBeenCalledTimes(1)
  expect(headline()).toBeNull()
  expect(localStorage.getItem(SIGNED_IN_KEY)).toBe('1')
})

it('lands on the diaries when the server cannot say', async () => {
  refresh.mockResolvedValue(null)
  render(<Home />)
  await waitFor(() => expect(replace).toHaveBeenCalledWith('/diaries'))
})

describe('a slow server', () => {
  beforeEach(() => jest.useFakeTimers())
  afterEach(() => jest.useRealTimers())

  it('is not waited for longer than a few seconds: the diaries, once', async () => {
    let answer!: (s: unknown) => void
    refresh.mockReturnValue(new Promise((ok) => { answer = ok }))
    render(<Home />)
    await act(async () => { jest.advanceTimersByTime(LANDING_WAIT_MS - 1) })
    expect(replace).not.toHaveBeenCalled()
    await act(async () => { jest.advanceTimersByTime(1) })
    expect(replace).toHaveBeenCalledWith('/diaries')
    // Too late: nobody is moved from the page they are reading.
    await act(async () => answer({ new_entries: 1, home: '/feed', own_diaries: [] }))
    expect(replace).toHaveBeenCalledTimes(1)
  })

  it('after leaving, nothing moves', async () => {
    refresh.mockReturnValue(new Promise(() => {}))
    render(<Home />).unmount()
    await act(async () => { jest.advanceTimersByTime(LANDING_WAIT_MS * 2) })
    expect(replace).not.toHaveBeenCalled()
  })
})

it('signed out sees the public page, without asking or going anywhere', () => {
  mockAuth = { user: null, loading: false }
  render(<Home />)
  expect(headline()).toBeInTheDocument()
  expect(refresh).not.toHaveBeenCalled()
  expect(replace).not.toHaveBeenCalled()
})

it('a sign-in that has ended: the mark goes, and the public page shows', () => {
  localStorage.setItem(SIGNED_IN_KEY, '1')
  document.documentElement.setAttribute(SIGNED_IN_ATTR, '')
  mockAuth = { user: null, loading: false }
  render(<Home />)
  expect(localStorage.getItem(SIGNED_IN_KEY)).toBeNull()
  expect(document.documentElement).not.toHaveAttribute(SIGNED_IN_ATTR)
  expect(headline()).toBeInTheDocument()
})

it('keeps the mark while it finds out who is signed in', () => {
  localStorage.setItem(SIGNED_IN_KEY, '1')
  mockAuth = { user: null, loading: true }
  render(<Home />)
  expect(replace).not.toHaveBeenCalled()
  expect(localStorage.getItem(SIGNED_IN_KEY)).toBe('1')
})

// Google and people without JavaScript read what the server sends, before anyone is known.
it('the public page is in the HTML the server sends', () => {
  mockAuth = { user: null, loading: true }
  const html = renderToStaticMarkup(<Home />)
  expect(html).toContain('automatically recorded')
  expect(html).toContain('href="/privacy"')
  expect(metadata.description).toContain('Google Calendar')
})

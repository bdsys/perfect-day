import { act, render, renderHook, screen, waitFor } from '@testing-library/react'
import { api } from '@/lib/api'
import { FeedSummaryProvider, useFeedSummary } from '@/lib/feed-summary'

let mockUser: { id: string } | null
let mockPath: string
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: mockUser, loading: false }) }))
jest.mock('next/navigation', () => ({ usePathname: () => mockPath }))
jest.mock('@/lib/api', () => ({ api: { feed: { summary: jest.fn() } } }))

const summary = api.feed.summary as jest.Mock
const answer = (n: number) => ({ new_entries: n, home: '/diaries', own_diaries: [] })

function Probe() {
  const { summary: s, failed, pathname } = useFeedSummary()
  return <p>{`${s ? s.new_entries : 'none'} ${failed ? 'failed' : 'ok'} ${pathname}`}</p>
}
const tree = () => <FeedSummaryProvider><Probe /></FeedSummaryProvider>

function comeBack() {
  act(() => { document.dispatchEvent(new Event('visibilitychange')) })
}

beforeEach(() => {
  jest.useFakeTimers({ now: new Date('2026-12-18T12:00:00Z') })
  mockUser = { id: 'u1' }
  mockPath = '/diaries'
  summary.mockReset().mockResolvedValue(answer(3))
})
afterEach(() => jest.useRealTimers())

it('loads the count when someone is signed in', async () => {
  render(tree())
  expect(await screen.findByText('3 ok /diaries')).toBeInTheDocument()
})

it('asks nothing signed out, or on a guest page', () => {
  mockUser = null
  const { unmount } = render(tree())
  unmount()
  mockUser = { id: 'u1' }
  for (const p of ['/p/secret', '/s/secret']) {
    mockPath = p
    render(tree()).unmount()
  }
  expect(summary).not.toHaveBeenCalled()
})

it('a phone left open catches up when it is looked at again, but not every few seconds', async () => {
  render(tree())
  await screen.findByText('3 ok /diaries')
  jest.advanceTimersByTime(5_000)
  comeBack()
  expect(summary).toHaveBeenCalledTimes(1)
  summary.mockResolvedValue(answer(5))
  jest.advanceTimersByTime(26_000)
  comeBack()
  expect(await screen.findByText('5 ok /diaries')).toBeInTheDocument()
})

it('a page change asks again only when the answer is old', async () => {
  const { rerender } = render(tree())
  await screen.findByText('3 ok /diaries')
  mockPath = '/photos'
  rerender(tree())
  expect(summary).toHaveBeenCalledTimes(1)
  jest.advanceTimersByTime(31_000)
  mockPath = '/profile'
  rerender(tree())
  await waitFor(() => expect(summary).toHaveBeenCalledTimes(2))
})

it('a failed call says so, and shows no count', async () => {
  summary.mockRejectedValue(new Error('down'))
  render(tree())
  expect(await screen.findByText('none failed /diaries')).toBeInTheDocument()
})

it('the next person never sees the last one’s count', async () => {
  const { rerender } = render(tree())
  await screen.findByText('3 ok /diaries')
  summary.mockReturnValue(new Promise(() => {}))
  mockUser = { id: 'u2' }
  rerender(tree())
  expect(screen.getByText('none ok /diaries')).toBeInTheDocument()
})

it('refresh: the answer to the latest question wins', async () => {
  let slow!: (v: unknown) => void
  summary.mockReturnValueOnce(new Promise((r) => { slow = r }))
  const { result } = renderHook(() => useFeedSummary(), { wrapper: FeedSummaryProvider })
  summary.mockResolvedValueOnce(answer(0))
  await act(async () => { await result.current.refresh() })
  await act(async () => { slow(answer(9)) })
  expect(result.current.summary?.new_entries).toBe(0)
})

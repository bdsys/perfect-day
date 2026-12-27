/**
 * What the API sends someone with view-only access about a diary (app/services/viewer_diary.py):
 * no settings, plan or calendar state. Every page that reads a diary must still open on it.
 */
import { render, screen } from '@testing-library/react'
import DiariesPage from '@/app/diaries/page'
import DiaryDetailPage from '@/app/diaries/[diaryId]/page'
import PhotoRequestsPage from '@/app/diaries/[diaryId]/photo-requests/page'
import DiarySettingsPage from '@/app/diaries/[diaryId]/settings/page'

jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null, AppHeader: () => null }))
jest.mock('@/components/ConfirmEmailReminder', () => ({ __esModule: true, default: () => null }))
jest.mock('@/lib/feed-summary', () => {
  const value = { summary: null, failed: false, pathname: null, refresh: jest.fn() }
  return { useFeedSummary: () => value }
})
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1', email: 'a@b.com' }, loading: false }
  return { useAuth: () => value }
})
jest.mock('next/navigation', () => {
  const router = { push: jest.fn(), replace: jest.fn() }
  const params = { diaryId: 'd1' }
  const search = new URLSearchParams()
  return { useRouter: () => router, useParams: () => params, useSearchParams: () => search }
})

const VIEWER_DIARY = {
  id: 'd1', name: 'Our days', role: 'viewer', owner_name: 'Sam',
  owner: { id: 'o1', name: 'Sam', avatar: { kind: 'initial' } },
  new_entries: 2, new_photos: 3,
  deletion_notice: { owner_name: 'Sam', deletes_on: '2026-12-30T12:00:00Z', becomes_yours: false, goes_to_name: null },
}

const ANSWERS: Record<string, unknown> = {
  '/v1/diaries': [VIEWER_DIARY],
  '/v1/diaries/d1': VIEWER_DIARY,
  '/v1/diaries/d1/scan': { can_scan: false },
  '/v1/diaries/d1/entries': [],
  '/v1/integrations': [],
}

beforeEach(() => {
  global.fetch = jest.fn(async (url: string) => {
    const body = ANSWERS[new URL(url, 'http://api').pathname]
    return body === undefined
      ? { ok: false, status: 403, json: async () => ({ error: { code: 'http_error', message: 'forbidden' } }) }
      : { ok: true, status: 200, json: async () => body }
  }) as unknown as typeof fetch
})

it('lists the diary', async () => {
  render(<DiariesPage />)
  const card = await screen.findByRole('link', { name: /Our days/ })
  expect(card).toHaveTextContent('Shared by Sam')
  expect(card).toHaveTextContent('Can view')
  expect(card).toHaveTextContent('2 new entries')
  expect(card).toHaveTextContent('3 new photos')
})

it('opens the diary, with nothing about the calendar', async () => {
  render(<DiaryDetailPage />)
  expect(await screen.findByRole('heading', { name: 'Our days' })).toBeInTheDocument()
  expect(screen.getByText('Shared by Sam')).toBeInTheDocument()
  expect(screen.getByText(/Sam is deleting their account/)).toBeInTheDocument()
  expect(await screen.findByText('No entries shared yet.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Leave diary' })).toBeInTheDocument()
  expect(screen.queryByText(/calendar/i)).toBeNull()
  expect(screen.queryByText('forbidden')).toBeNull()
})

it('says the settings are the owner’s instead of showing an empty form', async () => {
  render(<DiarySettingsPage />)
  expect(await screen.findByText('Only the diary owner can change these settings.')).toBeInTheDocument()
  expect(screen.queryByRole('textbox')).toBeNull()
  expect(screen.queryByRole('checkbox')).toBeNull()
})

it('opens the photo request page, which needs the time zone only for those who can ask', async () => {
  render(<PhotoRequestsPage />)
  expect(await screen.findByText("You can't ask for photos on this diary.")).toBeInTheDocument()
})

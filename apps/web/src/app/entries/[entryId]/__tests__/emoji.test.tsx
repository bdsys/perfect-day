import { act, fireEvent, render, screen } from '@testing-library/react'
import EntryDetailPage from '../page'
import { api, type Entry } from '@/lib/api'

jest.mock('frimousse', () => jest.requireActual('../../../../components/__mocks__/frimousse').fakeFrimousse(async () => ({})))
jest.mock('@/components/WhoCanSee', () => ({ WhoCanSee: () => null }))
jest.mock('@/components/EntryTalk', () => ({ EntryTalk: () => null }))
jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: {
    entries: { get: jest.fn() },
    photoImports: { listForEntry: async () => [] },
    integrations: { list: async () => [] },
    photoShares: { list: async () => [] },
    diaries: { looked: async () => {} },
  },
}))
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1', email: 'a@b.com' }, loading: false }
  return { useAuth: () => value }
})
jest.mock('next/navigation', () => {
  const router = { push: jest.fn(), replace: jest.fn() }
  const params = { entryId: 'e1' }
  const search = new URLSearchParams()
  return { useRouter: () => router, useParams: () => params, useSearchParams: () => search }
})

it('the title and the text each have a button of their own', async () => {
  ;(api.entries.get as jest.Mock).mockResolvedValue({
    id: 'e1', diary_id: 'd1', entry_date: '2026-05-16', entry_end_date: null, title: 'Zoo day', body_markdown: 'We saw lions.',
    body_source: 'llm', status: 'draft', events: [], photos: [], enrichments: [], suggestion: null, location: null,
    tz_override: null, can_edit: true, updated_at: '2026-05-16T00:00:00Z',
  } as unknown as Entry)
  render(<EntryDetailPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
  const title = screen.getByLabelText<HTMLInputElement>('Title')
  const body = screen.getByLabelText<HTMLTextAreaElement>('Body')
  title.focus()
  title.setSelectionRange(3, 3)
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add an emoji to the title' })) })
  fireEvent.click(screen.getByRole('button', { name: '🎉' }))
  expect(title).toHaveValue('Zoo🎉 day')
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add an emoji to the text' })) })
  fireEvent.click(screen.getByRole('button', { name: '🎉' }))
  expect(body).toHaveValue('We saw lions.🎉')
  expect(title).toHaveValue('Zoo🎉 day')
})

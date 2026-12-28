/**
 * What the API sends someone with view-only access (app/services/viewer_entry.py): the entry
 * without its events, rules, AI details or plan. The real entry page must still open on it.
 */
import { render, screen } from '@testing-library/react'
import EntryDetailPage from '@/app/entries/[entryId]/page'
import { api } from '../api'

jest.mock('@/components/EntryTalk', () => ({ EntryTalk: () => <p>talk</p> }))
jest.mock('@/components/PhotoThumbnail', () => ({ PhotoThumbnail: () => <span data-testid="thumb" /> }))
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null, AppHeader: () => null }))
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

const VIEWER_ANSWER = {
  id: 'e1', diary_id: 'd1', entry_date: '2026-05-16', entry_end_date: null, title: 'A big ball',
  body_markdown: 'We rolled.', // short: the page counts these words for its AI button
  status: 'published', published_at: '2026-05-17T00:00:00Z', deleted_at: null,
  created_at: '2026-05-16T00:00:00Z', updated_at: '2026-05-16T00:00:00Z',
  photos: [{ id: 'p1' }], enrichments: [],
  location: { name: 'Mukilteo, Washington', source: null, far: false },
  tz_override: null, can_edit: false, temperature_unit: 'F', talk: null,
}

function answerWith(body: unknown) {
  global.fetch = jest.fn().mockResolvedValue({
    ok: true, status: 200, json: async () => body,
  } as unknown as Response)
}

it('fills in what a viewer is not sent, for one entry and for a list', async () => {
  const empty = { events: [], rule_matches: [], last_generation: null, suggestion: null, flagged_tokens: null, plan: null }
  answerWith(VIEWER_ANSWER)
  expect(await api.entries.get('e1')).toMatchObject({ ...VIEWER_ANSWER, ...empty })
  answerWith([VIEWER_ANSWER])
  expect(await api.entries.list('d1')).toEqual([expect.objectContaining(empty)])
})

it('leaves what an owner or editor is sent as it is', async () => {
  const events = [{ id: 'ev1', summary: 'Swim' }]
  answerWith({ ...VIEWER_ANSWER, can_edit: true, events, body_source: 'llm', flagged_tokens: ['Swim'] })
  expect(await api.entries.get('e1')).toMatchObject({ events, body_source: 'llm', flagged_tokens: ['Swim'] })
})

it('opens the entry page for a viewer', async () => {
  answerWith(VIEWER_ANSWER)
  render(<EntryDetailPage />)

  expect(await screen.findByText('We rolled.')).toBeInTheDocument()
  expect(screen.getByTestId('entry-place')).toHaveTextContent('Mukilteo, Washington')
  expect(screen.getAllByTestId('thumb')).toHaveLength(1)
  expect(screen.queryByText(/Source events/)).toBeNull()
  expect(screen.queryByRole('button', { name: /AI/ })).toBeNull()
})

it('opens on what a friend tagged in it is sent (row 148): no diary, status or dates of change', async () => {
  answerWith({
    id: 'e1', entry_date: '2026-05-16', entry_end_date: null, title: 'A big ball', body_markdown: 'We rolled.',
    published_at: '2026-05-17T00:00:00Z', photos: [{ id: 'p1' }], enrichments: [], location: null, can_edit: false,
    temperature_unit: 'F', tagged: true, owner: { id: 'o', name: 'Sam', avatar: { kind: 'initial' } },
    tags: [{ id: 'u1', name: 'Eve', avatar: { kind: 'initial' } }],
  })
  render(<EntryDetailPage />)
  expect(await screen.findByText('We rolled.')).toBeInTheDocument()
  expect(screen.getByText('talk')).toBeInTheDocument()
  expect(screen.getByTestId('thumb')).toBeInTheDocument()
  // Only the entry was asked for: nothing about a diary they aren't in.
  const asked = (global.fetch as jest.Mock).mock.calls.map(([url]) => String(url))
  expect(asked.every((url) => url.endsWith('/v1/entries/e1'))).toBe(true)
})

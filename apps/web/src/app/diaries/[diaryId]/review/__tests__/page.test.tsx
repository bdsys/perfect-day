import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import ReviewDraftsPage from '../page'
import { api, ApiError, type Entry, type OwnerPlan } from '@/lib/api'
import { showDrafts } from '@/lib/talk'

jest.mock('@/components/AppHeader', () => ({
  __esModule: true,
  default: ({ back }: { back?: { href: string; label: string } }) => <a href={back?.href}>{back?.label}</a>,
}))
jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: {
    entries: {
      waitingDrafts: jest.fn(), markDraftsSeen: jest.fn(), publish: jest.fn(), discardDraft: jest.fn(),
      restore: jest.fn(), keepAsDraft: jest.fn(), get: jest.fn(), aiStatus: jest.fn(), acceptSuggestion: jest.fn(), dismissSuggestion: jest.fn(),
    },
    photos: { get: jest.fn() },
  },
}))
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1' }, loading: false }
  return { useAuth: () => value }
})
const mockRefresh = jest.fn()
jest.mock('@/lib/feed-summary', () => ({ useFeedSummary: () => ({ refresh: mockRefresh }) }))
jest.mock('next/navigation', () => {
  const router = { push: jest.fn(), replace: jest.fn() }
  const params = { diaryId: 'd1' }
  return { useRouter: () => router, useParams: () => params }
})

const e = api.entries as unknown as Record<string, jest.Mock>
const photoGet = api.photos.get as jest.Mock

const plan: OwnerPlan = {
  tier: 'free', plan_name: 'Free', ai_drafts_limit: 5, ai_drafts_left: 3, resets_on: '2026-12-01',
  photos_per_entry: 1, read_only: false, backfill: false, scan_past_days_max: 90,
}
const draft = (id: string, over: Partial<Entry> = {}): Entry =>
  ({
    id, diary_id: 'd1', entry_date: '2026-05-16', entry_end_date: null, title: `Title ${id}`, body_markdown: `Story ${id}`,
    body_source: 'llm', creation_source: 'manual', status: 'draft', flagged_tokens: [], events: [], photos: [], enrichments: [],
    suggestion: null, location: null, can_edit: true, ai_status: null, review_version: `v-${id}`, ...over,
  }) as unknown as Entry
const page = (entries: Entry[], over = {}) => ({
  entries, next_cursor: null, audience: { people: 1, names: ['Ana'], invited: 0 }, plan, temperature_unit: 'F', ...over,
})

let observers: ((seen: { isIntersecting: boolean }[]) => void)[]
const scroll = jest.fn()

beforeEach(() => {
  jest.resetAllMocks()
  observers = []
  window.history.replaceState(null, '', '/')
  Element.prototype.scrollIntoView = scroll
  global.IntersectionObserver = jest.fn((cb) => {
    observers.push(cb)
    return { observe: jest.fn(), disconnect: jest.fn() }
  }) as unknown as typeof IntersectionObserver
  e.markDraftsSeen.mockResolvedValue(undefined)
  e.waitingDrafts.mockResolvedValue(page([]))
  photoGet.mockResolvedValue(new Blob(['x']))
  global.URL.createObjectURL = jest.fn(() => 'blob:x')
  global.URL.revokeObjectURL = jest.fn()
})

const card = (id: string) => within(document.getElementById(`draft-${id}`)!)
const press = async (id: string, name: string) => {
  const button = await waitFor(() => {
    const b = card(id).getByRole('button', { name })
    expect(b).toBeEnabled()
    return b
  }, { timeout: 4000 }) // the cards rest for a moment after each action
  await act(async () => { fireEvent.click(button) })
}
const open = async (entries: Entry[], over = {}) => {
  e.waitingDrafts.mockResolvedValueOnce(page(entries, over))
  render(<ReviewDraftsPage />)
  await act(async () => {})
}

it('marks the drafts seen, then shows each in full in the order the server gives', async () => {
  const order: string[] = []
  e.markDraftsSeen.mockImplementation(async () => { order.push('seen') })
  e.waitingDrafts.mockImplementation(async () => { order.push('list'); return page([draft('a'), draft('b')]) })
  render(<ReviewDraftsPage />)
  await screen.findByText('Story a')
  expect(order).toEqual(['seen', 'list'])
  expect(mockRefresh).toHaveBeenCalled() // the header's count follows
  expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual(['Title a', 'Title b'])
  expect(card('a').getByText('Ana will see this.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /all/i })).not.toBeInTheDocument()
})

it('still opens when marking them seen fails', async () => {
  e.markDraftsSeen.mockRejectedValue(new Error('down'))
  await open([draft('a')])
  expect(screen.getByText('Story a')).toBeInTheDocument()
})

it('shows the words to check above the buttons', async () => {
  await open([draft('a', { flagged_tokens: ['Zoo'] }), draft('b')])
  const warning = card('a').getByText('Zoo')
  const publish = card('a').getByRole('button', { name: 'Publish' })
  expect(warning.compareDocumentPosition(publish) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(card('b').queryByText(/Verify before publishing/)).not.toBeInTheDocument()
})

it('publishes the version on screen, folds the card and stays with it', async () => {
  await open([draft('a'), draft('b')])
  e.publish.mockResolvedValue(draft('a', { status: 'published' }))
  await press('a', 'Publish')
  // The next card moved under the thumb: a second tap must not publish it unread.
  expect(card('b').getByRole('button', { name: 'Publish' })).toBeDisabled()
  expect(e.publish).toHaveBeenCalledWith('a', 'everyone', 'v-a')
  expect(card('a').getByText(/^Published:/)).toBeInTheDocument()
  expect(screen.queryByText('Story a')).not.toBeInTheDocument()
  expect(document.getElementById('draft-a')).toHaveFocus()
  expect(scroll).toHaveBeenCalled()
  await waitFor(() => expect(card('b').getByRole('button', { name: 'Publish' })).toBeEnabled(), { timeout: 4000 })
  expect(e.publish).toHaveBeenCalledTimes(1)
})

it('a draft that changed is not published: the new version is shown and published next', async () => {
  await open([draft('a')])
  e.publish.mockRejectedValueOnce(new ApiError(409, 'draft_changed', 'draft_changed'))
  e.get.mockResolvedValue(draft('a', { body_markdown: 'New words', review_version: 'v2' }))
  await press('a', 'Publish')
  expect(screen.getByText('New words')).toBeInTheDocument()
  expect(screen.getByText(/changed while you were reading/)).toBeInTheDocument()
  e.publish.mockResolvedValueOnce(draft('a', { status: 'published' }))
  await press('a', 'Publish')
  expect(e.publish).toHaveBeenLastCalledWith('a', 'everyone', 'v2')
})

it('"Not this one" goes to the trash and Undo brings it back', async () => {
  await open([draft('a'), draft('b')])
  e.discardDraft.mockResolvedValue(undefined)
  await press('a', 'Not this one')
  expect(card('a').getByText(/^Moved to Deleted entries:/)).toBeInTheDocument()
  e.restore.mockResolvedValue(draft('a'))
  // Tagged by the other parent since the card was read: Undo never says that nobody sees it.
  e.get.mockResolvedValue(draft('a', { guests: ['Kate'], review_version: 'v2' }))
  await press('a', 'Undo')
  expect(e.restore).toHaveBeenCalledWith('a')
  expect(screen.getByText('Story a')).toBeInTheDocument()
  expect(card('a').getByText('Ana will see this, and so will Kate, who is tagged.')).toBeInTheDocument()
})

it('Undo that can’t read the draft again keeps it, and Publish still asks whether it changed', async () => {
  await open([draft('a', { guests: ['Kate'] })])
  await press('a', 'Not this one')
  e.restore.mockResolvedValue(draft('a', { review_version: 'v2' }))
  e.get.mockRejectedValue(new ApiError(503, 'unavailable', 'unavailable'))
  await press('a', 'Undo')
  expect(card('a').getByText('Ana will see this, and so will Kate, who is tagged.')).toBeInTheDocument()
  e.publish.mockResolvedValue(draft('a', { status: 'published' }))
  await press('a', 'Publish')
  expect(e.publish).toHaveBeenCalledWith('a', 'everyone', 'v-a')
})

it.each(['published', 'just_us'] as const)('"Not this one" on an entry someone just made %s leaves it', async (status) => {
  await open([draft('a'), draft('b')])
  e.discardDraft.mockRejectedValue(new ApiError(409, 'not_a_draft', 'not_a_draft'))
  e.get.mockResolvedValue(draft('a', { status }))
  await press('a', 'Not this one')
  expect(card('a').getByText(/^Published:/)).toBeInTheDocument()
})

it('says so when a draft is gone, and when something fails', async () => {
  await open([draft('a'), draft('b')])
  e.publish.mockRejectedValueOnce(new ApiError(404, 'not_found', 'not_found')).mockRejectedValueOnce(new Error('down'))
  await press('a', 'Publish')
  expect(card('a').getByText(/^This draft is no longer here:/)).toBeInTheDocument()
  await press('b', 'Publish')
  expect(card('b').getByRole('alert')).toHaveTextContent('Could not publish it. Try again.')
  expect(screen.getByText('Story b')).toBeInTheDocument()
})

it('asks the server before saying "All caught up", and shows what arrived meanwhile', async () => {
  await open([draft('a')])
  e.publish.mockImplementation(async (id: string) => draft(id, { status: 'published' }))
  e.waitingDrafts.mockResolvedValueOnce(page([draft('c')])).mockResolvedValueOnce(page([]))
  await press('a', 'Publish')
  expect(await screen.findByText('Story c')).toBeInTheDocument()
  expect(screen.queryByText(/All caught up/)).not.toBeInTheDocument()
  await press('c', 'Publish')
  expect(await screen.findByText(/All caught up/)).toBeInTheDocument()
})

it('does not claim to be caught up when it could not ask', async () => {
  await open([draft('a')])
  e.publish.mockResolvedValue(draft('a', { status: 'published' }))
  e.waitingDrafts.mockRejectedValueOnce(new Error('down'))
  await press('a', 'Publish')
  expect(await screen.findByText('The drafts could not be loaded. Try again.')).toBeInTheDocument()
  expect(screen.queryByText(/All caught up/)).not.toBeInTheDocument()
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Try again' })) })
  expect(await screen.findByText(/All caught up/)).toBeInTheDocument()
})

it('the bell, tapped while this is open, brings in a new draft and leaves the others as they are', async () => {
  e.waitingDrafts.mockResolvedValueOnce(page([draft('a')]))
  render(<ReviewDraftsPage />)
  await screen.findByText('Story a')
  e.waitingDrafts.mockResolvedValue(page([draft('a', { body_markdown: 'Newer words' }), draft('b')]))
  await act(async () => showDrafts('another-diary'))
  expect(e.waitingDrafts).toHaveBeenCalledTimes(1)
  await act(async () => showDrafts('d1'))
  expect(await screen.findByText('Story b')).toBeInTheDocument()
  expect(screen.getByText('Story a')).toBeInTheDocument()
  expect(e.markDraftsSeen).toHaveBeenCalledTimes(2)
})

it('loads the next page after the last one shown', async () => {
  await open([draft('a')], { next_cursor: 'a' })
  e.waitingDrafts.mockResolvedValueOnce(page([draft('b')]))
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Show more drafts' })) })
  expect(e.waitingDrafts).toHaveBeenLastCalledWith('d1', 'a')
  expect(screen.getByText('Story a')).toBeInTheDocument()
  expect(screen.getByText('Story b')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Show more drafts' })).not.toBeInTheDocument()
})

it('a viewer gets the 404 in plain words and no drafts', async () => {
  e.waitingDrafts.mockReset().mockRejectedValue(new ApiError(404, 'not_found', 'not_found'))
  render(<ReviewDraftsPage />)
  expect(await screen.findByText(/Only people who can edit the diary/)).toBeInTheDocument()
  expect(screen.queryByText(/All caught up/)).not.toBeInTheDocument()
})

it('fetches photos only once the card is near the screen', async () => {
  await open([draft('a', { photos: [{ id: 'p1' }, { id: 'p2' }] as never })])
  expect(photoGet).not.toHaveBeenCalled()
  await act(async () => { observers.forEach((o) => o([{ isIntersecting: true }])) })
  expect(photoGet.mock.calls).toEqual([['p1', 'thumb'], ['p2', 'thumb']])
  fireEvent.click(screen.getByRole('button', { name: 'Photo 2 of 2' }))
  expect(await screen.findByRole('dialog', { name: 'Photo' })).toBeInTheDocument()
})

it('Edit goes to the entry and leaves the way back to this draft', async () => {
  await open([draft('a')])
  const edit = card('a').getByRole('link', { name: 'Edit' })
  expect(edit).toHaveAttribute('href', '/entries/a?from=review')
  edit.addEventListener('click', (ev) => ev.preventDefault())
  fireEvent.click(edit)
  expect(window.location.hash).toBe('#draft-a')
})

it('scrolls to the draft it was sent back to', async () => {
  window.history.replaceState(null, '', '#draft-b')
  await open([draft('a'), draft('b')])
  await waitFor(() => expect(scroll.mock.contexts).toContain(document.getElementById('draft-b')))
})

it('a read-only diary can be read but not changed', async () => {
  await open([draft('a')], { plan: { ...plan, read_only: true } })
  expect(screen.getByText(/read-only on the Free plan/)).toBeInTheDocument()
  expect(card('a').getByRole('button', { name: 'Publish' })).toBeDisabled()
  expect(card('a').getByRole('button', { name: 'Not this one' })).toBeDisabled()
})

it('an empty draft offers no Publish', async () => {
  await open([draft('a', { body_markdown: null })])
  expect(card('a').getByText('Nothing written for this day yet.')).toBeInTheDocument()
  expect(card('a').queryByRole('button', { name: 'Publish' })).not.toBeInTheDocument()
})

it("shows the AI's suggestion, which publishing would discard, and takes it", async () => {
  const suggestion = { title: 'T2', body_markdown: 'Suggested words', flagged_tokens: [], body_source: 'llm_polished', created_at: '2026-05-16T00:00:00Z' }
  await open([draft('a', { suggestion } as never)])
  expect(screen.getByText('Suggested words')).toBeInTheDocument()
  e.acceptSuggestion.mockResolvedValue(draft('a', { title: 'T2', body_markdown: 'Suggested words', review_version: 'v2' }))
  e.get.mockResolvedValue(draft('a', { body_markdown: 'Suggested words', guests: ['Kate'], review_version: 'v2' }))
  await press('a', 'Accept')
  expect(card('a').getByText('Ana will see this, and so will Kate, who is tagged.')).toBeInTheDocument()
  e.publish.mockResolvedValue(draft('a', { status: 'published' }))
  await press('a', 'Publish')
  expect(e.publish).toHaveBeenCalledWith('a', 'everyone', 'v2')
})

describe('while the AI writes', () => {
  beforeEach(() => jest.useFakeTimers())
  afterEach(() => jest.useRealTimers())
  const tick = () => act(async () => { await jest.advanceTimersByTimeAsync(3000) })

  it('a draft without a story shows as being written, then appears', async () => {
    e.aiStatus.mockResolvedValue({ a: 'writing' })
    await open([draft('a', { body_markdown: null, ai_status: 'writing' })])
    expect(card('a').getByText('AI is writing…')).toBeInTheDocument()
    expect(card('a').queryByRole('button', { name: 'Publish' })).not.toBeInTheDocument()
    e.aiStatus.mockResolvedValue({})
    e.get.mockResolvedValue(draft('a'))
    e.markDraftsSeen.mockClear()
    await tick()
    expect(card('a').getByText('Story a')).toBeInTheDocument()
    expect(card('a').getByRole('button', { name: 'Publish' })).toBeEnabled()
    expect(e.markDraftsSeen).toHaveBeenCalled() // it finished on screen: not news later
  })

  it('a story on screen is not swapped: a newer version is offered', async () => {
    e.aiStatus.mockResolvedValue({ a: 'writing' })
    await open([draft('a', { ai_status: 'writing' })])
    e.aiStatus.mockResolvedValue({})
    e.get.mockResolvedValue(draft('a', { body_markdown: 'Newer words', review_version: 'v2' }))
    await tick()
    expect(card('a').getByText('Story a')).toBeInTheDocument()
    await act(async () => { fireEvent.click(card('a').getByRole('button', { name: 'Show it' })) })
    expect(card('a').getByText('Newer words')).toBeInTheDocument()
  })

  it('a draft whose event was cancelled meanwhile is gone', async () => {
    e.aiStatus.mockResolvedValue({ a: 'writing' })
    await open([draft('a', { body_markdown: null, ai_status: 'writing' }), draft('b')])
    e.aiStatus.mockResolvedValue({})
    e.get.mockRejectedValue(new ApiError(404, 'not_found', 'not_found'))
    await tick()
    expect(card('a').getByText(/no longer here/)).toBeInTheDocument()
  })
})

it('says when a draft shares itself, and Keep as draft leaves it there to read (row 169)', async () => {
  const self_share = { state: 'scheduled' as const, reason: null, shares_at: null, people: 1 }
  await open([draft('a', { self_share })])
  expect(card('a').getByText('Shares itself with 1 person in about 24 hours')).toBeInTheDocument()
  expect(card('a').queryByRole('button', { name: 'Share now' })).toBeNull() // Publish does that here
  e.keepAsDraft.mockResolvedValue({ ...self_share, state: 'waiting', reason: 'kept' })
  await press('a', 'Keep as draft')
  expect(card('a').getByText('Story a')).toBeInTheDocument()
  expect(card('a').getByText('This stays a draft until you publish it.')).toBeInTheDocument()
})

it('back on the page, each card says what is true now, and its text stays (row 169)', async () => {
  const waits = { state: 'waiting' as const, reason: 'no_photo' as const, shares_at: null, people: 1 }
  const soon = { ...waits, state: 'scheduled' as const, reason: null }
  await open([draft('a', { self_share: waits }), draft('b', { self_share: soon })])
  e.waitingDrafts.mockResolvedValue(page([draft('a', { self_share: soon })]))
  e.get.mockResolvedValue(draft('b', { status: 'published', self_share: null }))
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')) })
  expect(card('a').getByText('Shares itself with 1 person in about 24 hours')).toBeInTheDocument()
  expect(card('a').getByText('Story a')).toBeInTheDocument()
  expect(card('b').getByText(/^Published:/)).toBeInTheDocument()
})

it('pressed too late, the card says so (row 169)', async () => {
  await open([draft('a', { self_share: { state: 'scheduled', reason: null, shares_at: null, people: 1 } })])
  e.keepAsDraft.mockRejectedValue(new ApiError(409, 'already_shared', 'already_shared'))
  e.get.mockResolvedValue(draft('a', { status: 'published', self_share: null }))
  await press('a', 'Keep as draft')
  expect(card('a').getByRole('alert')).toHaveTextContent('Too late: it was shared a moment ago.')
  expect(card('a').getByRole('link', { name: 'View' })).toBeInTheDocument()
})

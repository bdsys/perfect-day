import { act, fireEvent, render, screen } from '@testing-library/react'
import EntryDetailPage from '../page'
import { api, ApiError, type Entry, type WhoCanSeeList } from '@/lib/api'
import { CONFIRM_EVERYONE, CONFIRM_PRIVATE } from '@/lib/entryAudience'

jest.mock('@/components/EntryTalk', () => ({
  EntryTalk: ({ justUs }: { justUs: boolean }) => <p>{`talk, private: ${justUs}`}</p>,
}))
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null }))
jest.mock('@/components/AddPhotos', () => ({ AddPhotos: () => null }))
jest.mock('@/components/EntryPlace', () => ({ EntryPlace: () => null }))
jest.mock('@/components/GooglePhotosPick', () => ({ GooglePhotosPick: () => null }))
jest.mock('@/components/PhotoImportNotice', () => ({ PhotoImportNotice: () => null }))
jest.mock('@/components/PhotoThumbnail', () => ({ PhotoThumbnail: () => <span data-testid="thumb" /> }))
jest.mock('@/components/SendPhotos', () => ({ __esModule: true, default: () => <button>Send photos</button> }))
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      entries: { get: jest.fn(), publish: jest.fn(), setAudience: jest.fn(), unpublish: jest.fn(), patch: jest.fn(), keepAsDraft: jest.fn(), whoCanSee: jest.fn() },
      // A plain function, so resetAllMocks keeps it answering.
      diaries: { looked: () => Promise.resolve() },
    },
  }
})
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

const entries = api.entries as jest.Mocked<typeof api.entries>
const entry = (status: Entry['status'], over: Partial<Entry> = {}) =>
  ({
    id: 'e1', diary_id: 'd1', entry_date: '2026-12-01', entry_end_date: null, title: 'T', body_markdown: 'Body',
    body_source: 'user', status, events: [], photos: [{ id: 'p1' }], enrichments: [], suggestion: null,
    can_edit: true, updated_at: '2026-12-01T00:00:00Z', ...over,
  }) as unknown as Entry

let confirmed: jest.SpyInstance

async function show(first: Entry) {
  entries.get.mockResolvedValue(first)
  entries.whoCanSee.mockResolvedValue(seenBy(first.status))
  render(<EntryDetailPage />)
  await screen.findByText('Body')
}
const button = (name: string) => screen.getByRole('button', { name })
const click = async (el: HTMLElement) => act(async () => { fireEvent.click(el) })
/** The list, opened, for an entry that is *status* now. */
const openList = async (status: Entry['status']) => {
  entries.whoCanSee.mockResolvedValue(seenBy(status))
  await click(screen.getByRole('button', { name: /^Who can see this/ }))
}
const seenBy = (status: Entry['status']): WhoCanSeeList => ({
  status, owner: { id: 'u1', name: 'Sam', avatar: { kind: 'initial' } }, people: status === 'published' ? 3 : null,
  members: null, others: 1, invited: 0, outside: [], sent: [],
})
const comeBack = async () => act(async () => { document.dispatchEvent(new Event('visibilitychange')) })

beforeEach(() => {
  jest.resetAllMocks()
  confirmed = jest.spyOn(window, 'confirm').mockReturnValue(true)
})

it('Publish is for everyone, in one tap, unless "Just for us" is ticked', async () => {
  await show(entry('draft'))
  expect(screen.getByLabelText('Just for us')).not.toBeChecked()
  entries.publish.mockResolvedValue(entry('published'))
  entries.whoCanSee.mockResolvedValue(seenBy('published'))
  await click(button('Publish'))
  expect(entries.publish).toHaveBeenCalledWith('e1', 'everyone', undefined)
  expect(confirmed).not.toHaveBeenCalled()
  expect(button('Who can see this: 3 people')).toBeInTheDocument()
  expect(screen.queryByLabelText('Just for us')).toBeNull()
  expect(screen.getByText('talk, private: false')).toBeInTheDocument()
})

it('ticked, the button and a line say who will see it', async () => {
  await show(entry('draft'))
  await click(screen.getByLabelText('Just for us'))
  expect(screen.getByText('Only you and the people who can edit this diary will see it.')).toBeInTheDocument()
  entries.publish.mockResolvedValue(entry('just_us'))
  entries.whoCanSee.mockResolvedValue(seenBy('just_us'))
  await click(button('Publish just for us'))
  expect(entries.publish).toHaveBeenCalledWith('e1', 'us', undefined)
  expect(screen.getByText('Just for us')).toHaveClass('status-badge')
  expect(screen.getByText('talk, private: true')).toBeInTheDocument()
})

it('a private entry sends no photos and has no Unpublish', async () => {
  await show(entry('just_us'))
  expect(screen.getByTestId('thumb')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Send photos' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Unpublish' })).toBeNull()
  expect(button('Delete')).toBeInTheDocument()
})

it.each([
  ['published', 'Make it just for us', CONFIRM_PRIVATE, 'us', 'just_us'],
  ['just_us', 'Share with everyone', CONFIRM_EVERYONE, 'everyone', 'published'],
] as const)('from %s: "%s" asks first', async (from, label, question, audience, to) => {
  await show(entry(from))
  await openList(from)
  confirmed.mockReturnValueOnce(false)
  await click(button(label))
  expect(confirmed).toHaveBeenCalledWith(question)
  expect(entries.setAudience).not.toHaveBeenCalled()

  entries.setAudience.mockResolvedValue(entry(to))
  entries.whoCanSee.mockResolvedValue(seenBy(to))
  await click(button(label))
  expect(entries.setAudience).toHaveBeenCalledWith('e1', audience)
  expect(screen.queryByRole('button', { name: label })).toBeNull()
})

it('says so when it could not be changed', async () => {
  await show(entry('published'))
  await openList('published')
  entries.setAudience.mockRejectedValue(new Error('down'))
  await click(button('Make it just for us'))
  expect(screen.getByText('That was not changed. Try again.')).toBeInTheDocument()
  expect(button('Make it just for us')).toBeEnabled()
})

it('a viewer is shown none of this', async () => {
  await show(entry('published', { can_edit: false }))
  expect(screen.queryByText(/can see this/)).toBeNull()
  expect(entries.whoCanSee).not.toHaveBeenCalled()
  expect(screen.queryByText('Just for us')).toBeNull()
})

it('someone who comes back to an entry that is private now sees it no more', async () => {
  await show(entry('published', { can_edit: false }))
  entries.get.mockRejectedValue(new ApiError(404, 'not_found'))
  await comeBack()
  expect(screen.getByText('Entry not found.')).toBeInTheDocument()
  expect(screen.queryByText('Body')).toBeNull()
  expect(screen.queryByTestId('thumb')).toBeNull()
})

it('coming back without a connection changes nothing', async () => {
  await show(entry('published', { can_edit: false }))
  entries.get.mockRejectedValue(new TypeError('Failed to fetch'))
  await comeBack()
  expect(screen.getByText('Body')).toBeInTheDocument()
})

it('Unpublish on a page the other parent has overtaken shows what it is now', async () => {
  await show(entry('published'))
  entries.unpublish.mockRejectedValue(new ApiError(409, 'just_us'))
  entries.get.mockResolvedValue(entry('just_us'))
  await click(button('Unpublish'))
  await openList('just_us')
  expect(screen.getByText(/can’t go back to a draft/)).toBeInTheDocument()
  expect(button('Share with everyone')).toBeInTheDocument()
})

describe('a draft that shares itself (row 169)', () => {
  const self_share = { state: 'scheduled' as const, reason: null, shares_at: null, people: 2 }

  it('says so at the top, and can be kept', async () => {
    await show(entry('draft', { self_share }))
    expect(screen.getByText('Shares itself in about 24 hours')).toHaveClass('status-sharing')
    expect(screen.getByText('Shares itself with 2 people in about 24 hours')).toBeInTheDocument()
    entries.keepAsDraft.mockResolvedValue({ ...self_share, state: 'waiting', reason: 'kept' })
    await click(button('Keep as draft'))
    expect(screen.getByText('draft')).toHaveClass('status-draft')
  })

  it('after a change, whose answer does not say, it asks again', async () => {
    await show(entry('draft', { self_share: { ...self_share, state: 'waiting', reason: 'words' } }))
    await click(button('Edit'))
    entries.patch.mockResolvedValue(entry('draft', { review_version: 'v2', self_share: null }))
    entries.get.mockResolvedValue(entry('draft', { review_version: 'v2', self_share }))
    await click(button('Save'))
    expect(screen.getByText('Shares itself in about 24 hours')).toBeInTheDocument()
  })

  it('back on the page after it went out, it is an entry', async () => {
    await show(entry('draft', { self_share }))
    entries.get.mockResolvedValue(entry('published'))
    await comeBack()
    expect(screen.getByText('published')).toHaveClass('status-badge')
    expect(screen.queryByText(/^Shares itself/)).toBeNull()
  })
})

describe('a draft that shares itself, later (row 169)', () => {
  const waits = { state: 'waiting' as const, reason: 'no_photo' as const, shares_at: null, people: 2 }
  const soon = { ...waits, state: 'scheduled' as const, reason: null }

  it('back on the page after a co-parent added a photo, it says that it goes out', async () => {
    await show(entry('draft', { self_share: waits }))
    entries.get.mockResolvedValue(entry('draft', { self_share: soon }))
    await comeBack()
    expect(screen.getByText('Shares itself in about 24 hours')).toBeInTheDocument()
  })

  it('pressed too late, it says so', async () => {
    await show(entry('draft', { self_share: soon }))
    entries.keepAsDraft.mockRejectedValue(new ApiError(409, 'already_shared', 'already_shared'))
    entries.get.mockResolvedValue(entry('published'))
    await click(button('Keep as draft'))
    expect(screen.getByText('published')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Too late: it was shared a moment ago.')
  })

  it('asks again when it could not find out after a change', async () => {
    await show(entry('draft', { self_share: soon }))
    jest.useFakeTimers()
    try {
      await click(button('Edit'))
      entries.patch.mockResolvedValue(entry('draft', { review_version: 'v2', self_share: null }))
      entries.get.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(entry('draft', { review_version: 'v2', self_share: soon }))
      await click(button('Save'))
      expect(screen.queryByText(/^Shares itself/)).toBeNull()
      await act(async () => { jest.advanceTimersByTime(5_000) })
      expect(screen.getByText('Shares itself in about 24 hours')).toBeInTheDocument()
    } finally {
      jest.useRealTimers()
    }
  })
})

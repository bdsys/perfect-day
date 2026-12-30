/** Row 148: tagging friends on the entry page, and the page a tagged friend gets. */
import { act, fireEvent, render, screen } from '@testing-library/react'
import EntryDetailPage from '../page'
import { api, ApiError, type Entry, type Person } from '@/lib/api'
import { showEntry } from '@/lib/talk'

jest.mock('@/components/EntryTalk', () => ({
  EntryTalk: ({ tagged }: { tagged?: string }) => <p>{`talk, tagged: ${tagged}`}</p>,
}))
jest.mock('@/components/AppHeader', () => ({
  __esModule: true,
  default: ({ back }: { back: { href: string; label: string } }) => <a href={back.href}>{back.label}</a>,
}))
jest.mock('@/components/AddPhotos', () => ({ AddPhotos: () => null }))
jest.mock('@/components/GooglePhotosPick', () => ({ GooglePhotosPick: () => null }))
jest.mock('@/components/WhoCanSee', () => ({
  WhoCanSee: ({ tags }: { tags: { name: string }[] }) => <p>{`who sees, tagged: ${tags.map((p) => p.name)}`}</p>,
}))
jest.mock('@/components/PhotoImportNotice', () => ({ PhotoImportNotice: () => null }))
jest.mock('@/components/PhotoThumbnail', () => ({ PhotoThumbnail: () => <span data-testid="thumb" /> }))
const mockLooked = jest.fn((id: string) => Promise.resolve(id))
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      entries: { get: jest.fn(), patch: jest.fn(), publish: jest.fn(), taggable: jest.fn(), tag: jest.fn(), untag: jest.fn() },
      diaries: { looked: (id: string) => mockLooked(id) },
    },
  }
})
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'me', email: 'a@b.com' }, loading: false }
  return { useAuth: () => value }
})
const mockPush = jest.fn()
jest.mock('next/navigation', () => {
  const router = { push: (to: string) => mockPush(to), replace: jest.fn() }
  const params = { entryId: 'e1' }
  const search = new URLSearchParams()
  return { useRouter: () => router, useParams: () => params, useSearchParams: () => search }
})

const entries = api.entries as jest.Mocked<typeof api.entries>
const person = (id: string, name: string): Person => ({ id, name, avatar: { kind: 'initial' } })
const kate = person('k', 'Kate')
const entry = (over: Partial<Entry> = {}) =>
  ({
    id: 'e1', diary_id: 'd1', entry_date: '2026-12-01', entry_end_date: null, title: 'Beach', body_markdown: 'Sand.',
    body_source: 'user', status: 'published', events: [], photos: [], enrichments: [], suggestion: null,
    can_edit: true, updated_at: '2026-12-01T00:00:00Z', tags: [], guests: [], ...over,
  }) as unknown as Entry

const button = (name: string) => screen.getByRole('button', { name })
const click = async (el: HTMLElement) => act(async () => { fireEvent.click(el) })
const body = () => screen.getByLabelText('Body') as HTMLTextAreaElement
const type = async (text: string) =>
  act(async () => { fireEvent.change(body(), { target: { value: text, selectionStart: text.length } }) })

async function show(first: Entry) {
  entries.get.mockResolvedValue(first)
  render(<EntryDetailPage />)
  await screen.findByText('Beach')
}

beforeEach(() => {
  jest.clearAllMocks()
  entries.taggable.mockResolvedValue([kate, person('s', 'Sam')])
})

it('a tag from the line shows at once, also beside who can see the entry and to the comments', async () => {
  await show(entry())
  expect(screen.getByText('who sees, tagged:')).toBeInTheDocument()
  entries.tag.mockResolvedValue([kate])
  entries.get.mockResolvedValue(entry({ tags: [kate], guests: ['Kate'] }))
  await click(button('Tag someone'))
  await click(button('Kate'))
  expect(screen.getByText('With Kate')).toBeInTheDocument()
  expect(screen.getByText('who sees, tagged: Kate')).toBeInTheDocument()
  expect(screen.getByText('talk, tagged: k')).toBeInTheDocument()
})

it('a name picked with @ is saved with the text, and only then', async () => {
  await show(entry())
  await click(button('Edit'))
  await type('Sand with @kat')
  await click(button('Kate'))
  expect(body()).toHaveValue('Sand with Kate')
  expect(screen.getByText('Kate will be tagged when you save.')).toBeInTheDocument()
  expect(entries.tag).not.toHaveBeenCalled()
  // What a save answers has no tags; the page asks for them.
  entries.patch.mockResolvedValue(entry({ body_markdown: 'Sand with Kate', tags: null, guests: null }))
  entries.get.mockResolvedValue(entry({ body_markdown: 'Sand with Kate', tags: [kate], guests: ['Kate'] }))
  await click(button('Save'))
  expect(entries.patch).toHaveBeenCalledWith('e1', expect.objectContaining({ body_markdown: 'Sand with Kate', add_tags: ['k'] }))
  expect(screen.getByText('With Kate')).toBeInTheDocument()
})

it('a pick can be taken back before saving, and Cancel drops it', async () => {
  await show(entry())
  await click(button('Edit'))
  await type('Sand with @kat')
  await click(button('Kate'))
  await click(button('Don’t tag Kate'))
  expect(body()).toHaveValue('Sand with Kate')
  entries.patch.mockResolvedValue(entry({ body_markdown: 'Sand with Kate' }))
  await click(button('Save'))
  expect(entries.patch.mock.calls[0][1]).not.toHaveProperty('add_tags')

  await click(button('Edit'))
  await type('Sand with @kat')
  await click(button('Kate'))
  await click(button('Cancel'))
  await click(button('Edit'))
  expect(screen.queryByText(/will be tagged/)).toBeNull()
})

it('taking the name out of the text leaves the tag, and the page says nothing of it', async () => {
  await show(entry({ tags: [kate], guests: ['Kate'], body_markdown: 'With Kate at the sea' }))
  await click(button('Edit'))
  await type('At the sea')
  entries.patch.mockResolvedValue(entry({ body_markdown: 'At the sea', tags: null, guests: null }))
  await click(button('Save'))
  expect(entries.untag).not.toHaveBeenCalled()
  expect(screen.getByText('With Kate')).toBeInTheDocument()
})

it('a save refused over a tag keeps the form as it is and says why', async () => {
  await show(entry())
  await click(button('Edit'))
  await type('Sand with @kat')
  await click(button('Kate'))
  entries.patch.mockRejectedValue(new ApiError(409, 'too_many_tags', 'too_many_tags'))
  await click(button('Save'))
  expect(screen.getByText(/An entry can have up to 10 people tagged/)).toBeInTheDocument()
  expect(body()).toHaveValue('Sand with Kate')
  expect(screen.getByText('Kate will be tagged when you save.')).toBeInTheDocument()
})

describe('for a tagged friend outside the diary', () => {
  // As api.entries.get fills it in: no diary to name or go to.
  const theirs = (over: Partial<Entry> = {}) =>
    entry({ diary_id: '', can_edit: false, tagged: true, owner: person('o', 'Sam'), tags: [person('me', 'Eve'), kate], ...over })

  it('shows whose entry it is, leads back to the Feed and asks nothing of the diary', async () => {
    await show(theirs())
    expect(screen.getByRole('link', { name: '← Feed' })).toHaveAttribute('href', '/feed')
    expect(screen.getByText('From Sam')).toBeInTheDocument()
    expect(screen.getByText('With Eve and Kate')).toBeInTheDocument()
    expect(mockLooked).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /Tag someone|Edit|Delete/ })).toBeNull()
    expect(screen.queryByText(/who sees/)).toBeNull()
  })

  it('removing the tag goes back to the Feed', async () => {
    jest.spyOn(window, 'confirm').mockReturnValue(true)
    entries.untag.mockResolvedValue()
    await show(theirs())
    await click(button('Remove my tag'))
    expect(mockPush).toHaveBeenCalledWith('/feed')
  })

  it('back on a page that was closed meanwhile, the entry is gone', async () => {
    await show(theirs())
    entries.get.mockRejectedValue(new ApiError(404, 'not_found', 'not_found'))
    await act(async () => document.dispatchEvent(new Event('visibilitychange')))
    expect(screen.getByText('Entry not found.')).toBeInTheDocument()
    expect(screen.queryByText('Sand.')).toBeNull()
  })
})

it('someone in the diary who takes their tag off stays on the page', async () => {
  jest.spyOn(window, 'confirm').mockReturnValue(true)
  entries.untag.mockResolvedValue()
  await show(entry({ can_edit: false, tags: [person('me', 'Eve')] }))
  await click(button('Remove my tag'))
  expect(mockPush).not.toHaveBeenCalled()
  expect(screen.queryByText('With Eve')).toBeNull()
})

describe('a tag the other parent made while the page was open', () => {
  const draft = (over: Partial<Entry> = {}) => entry({ status: 'draft', review_version: 'v1', ...over })
  const changed = draft({ review_version: 'v2', tags: [kate], guests: ['Kate'] })

  it('stops Publish, and shows who would see it', async () => {
    await show(draft())
    entries.publish.mockRejectedValue(new ApiError(409, 'draft_changed', 'draft_changed'))
    entries.get.mockResolvedValue(changed)
    await click(button('Publish'))
    expect(entries.publish).toHaveBeenCalledWith('e1', 'everyone', 'v1')
    expect(screen.getByText('This draft changed while it was open, so it wasn’t published. This is how it is now.')).toBeInTheDocument()
    expect(screen.getByText('With Kate')).toBeInTheDocument()
    entries.publish.mockResolvedValue(entry({ tags: null, guests: null }))
    await click(button('Publish'))
    expect(entries.publish).toHaveBeenLastCalledWith('e1', 'everyone', 'v2')
    expect(screen.queryByText(/changed while it was open/)).toBeNull()
  })

  it('shows on coming back to the page, and from the notice about it', async () => {
    await show(draft())
    entries.get.mockResolvedValue(changed)
    await act(async () => document.dispatchEvent(new Event('visibilitychange')))
    expect(screen.getByText('With Kate')).toBeInTheDocument()
    entries.get.mockResolvedValue(draft({ review_version: 'v3' }))
    await act(async () => showEntry('e1'))
    expect(screen.queryByText('With Kate')).toBeNull()
  })

  it('leaves what is being written alone', async () => {
    await show(draft())
    await click(button('Edit'))
    await type('Half a')
    entries.get.mockClear()
    await act(async () => showEntry('e1'))
    expect(entries.get).not.toHaveBeenCalled()
    expect(body()).toHaveValue('Half a')
  })
})

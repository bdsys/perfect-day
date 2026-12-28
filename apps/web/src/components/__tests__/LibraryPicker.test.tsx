import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { LibraryPicker } from '../LibraryPicker'
import { api, ApiError, type Entry, type Photo } from '../../lib/api'
import { PHOTO_LIMIT_NOTE } from '../../lib/plan'
import * as photoDaysModule from '../../lib/photoDays'

jest.mock('../PhotoThumbnail', () => ({
  PhotoThumbnail: ({ photoId }: { photoId: string }) => <span data-testid={`lib-${photoId}`} />,
}))
jest.mock('../../lib/photoDays', () => ({ __esModule: true, ...jest.requireActual('../../lib/photoDays') }))
jest.mock('../../lib/api', () => ({
  ...jest.requireActual('../../lib/api'),
  api: { entries: { get: jest.fn() }, photos: { attachToEntry: jest.fn() } },
}))
const attach = api.photos.attachToEntry as jest.Mock
const getEntry = api.entries.get as jest.Mock

const photo = (id: string, day: string | null): Photo => ({
  id, mime_type: 'image/jpeg', bytes: 1, taken_at: day && new Date(`${day}T12:00:00`).toISOString(),
  lat: null, lon: null, source: 'upload', finalized_at: '', created_at: '', deleted_at: null, has_thumbnail: true,
})
const entry = (photos: Photo[] = [], over: Partial<Entry> = {}) =>
  ({ id: 'e1', entry_date: '2026-05-16', entry_end_date: null, photos, ...over }) as Entry
const THAT_DAY = ['a', 'b', 'c'].map((id) => photo(id, '2026-05-16'))

function show(photos: Photo[], { on = entry(), room = null as number | null } = {}) {
  const onChanged = jest.fn()
  const picker = (e: Entry, r: number | null) => <LibraryPicker entry={e} photos={photos} room={r} onChanged={onChanged} />
  const { rerender } = render(picker(on, room))
  return { onChanged, again: (e: Entry, r: number | null = room) => rerender(picker(e, r)) }
}
const tick = (id: string) => screen.getByTestId(`lib-${id}`).closest('button')!
const shown = () => screen.queryAllByTestId(/^lib-/).map((el) => el.dataset.testid!.slice(4))
const ticked = () => shown().filter((id) => tick(id).getAttribute('aria-pressed') === 'true')
const settle = () => act(async () => {})
const press = (name: string | RegExp) => act(async () => { fireEvent.click(screen.getByRole('button', { name })) })

beforeEach(() => {
  jest.resetAllMocks()
  attach.mockResolvedValue({})
  getEntry.mockResolvedValue(entry())
})

it('shows the entry’s day with its date; the other days wait behind "Show more"', async () => {
  show([...THAT_DAY, photo('old', '2026-05-01'), photo('none', null)])
  const day = screen.getByRole('group', { name: /May 16, 2026/ })
  expect(within(day).getAllByTestId(/^lib-/)).toHaveLength(3)
  expect(shown()).toEqual(['a', 'b', 'c'])
  await press('Show more')
  expect(shown()).toEqual(['a', 'b', 'c', 'old', 'none'])
  expect(screen.getByRole('group', { name: 'No date' })).toContainElement(tick('none'))
  expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull()
})

it('says so when there is nothing from the entry’s day, and shows the nearest', () => {
  show([photo('near', '2026-05-14'), photo('far', '2026-05-01')])
  expect(screen.getByText('No other photos from this day. These are the closest.')).toBeInTheDocument()
  expect(shown()).toEqual(['near'])
})

it('an empty library says so', () => {
  show([])
  expect(screen.getByText('No other photos in your library.')).toBeInTheDocument()
})

it('a tap ticks and another unticks; nothing is added and nothing moves', () => {
  show(THAT_DAY)
  fireEvent.click(tick('b'))
  expect(ticked()).toEqual(['b'])
  expect(screen.getByRole('button', { name: 'Add 1 photo' })).toBeEnabled()
  fireEvent.click(tick('a'))
  expect(screen.getByRole('button', { name: 'Add 2 photos' })).toBeEnabled()
  fireEvent.click(tick('b'))
  expect(ticked()).toEqual(['a'])
  expect(shown()).toEqual(['a', 'b', 'c'])
  fireEvent.click(tick('a'))
  expect(screen.queryByRole('button', { name: /^Add \d/ })).toBeNull()
  expect(attach).not.toHaveBeenCalled()
})

it('"Select all" ticks the day and becomes "Clear"', async () => {
  show(THAT_DAY)
  await press(/^Select all/)
  expect(ticked()).toEqual(['a', 'b', 'c'])
  await press(/^Clear/)
  expect(ticked()).toEqual([])
})

it('adds what is ticked, across days, and reloads the entry once', async () => {
  const after = entry(THAT_DAY)
  getEntry.mockResolvedValue(after)
  const { onChanged } = show([...THAT_DAY, photo('old', '2026-05-01')])
  await press(/^Select all/)
  await press('Show more')
  fireEvent.click(tick('old'))
  await press('Add 4 photos')
  expect(attach.mock.calls).toEqual([['e1', 'a'], ['e1', 'b'], ['e1', 'c'], ['e1', 'old']])
  expect(getEntry).toHaveBeenCalledTimes(1)
  expect(onChanged.mock.calls).toEqual([[after]])
  expect(shown()).toEqual([])
})

it('a double tap adds once, and says it is working', async () => {
  let done!: () => void
  attach.mockImplementation(() => new Promise<void>((r) => { done = r }))
  show(THAT_DAY)
  fireEvent.click(tick('a'))
  const add = screen.getByRole('button', { name: 'Add 1 photo' })
  await act(async () => { fireEvent.click(add); fireEvent.click(add) })
  expect(screen.getByRole('button', { name: 'Adding…' })).toBeDisabled()
  await act(async () => { done() })
  expect(attach).toHaveBeenCalledTimes(1)
})

it('photos already on the entry are left out', () => {
  show(THAT_DAY, { on: entry([THAT_DAY[0]]) })
  expect(shown()).toEqual(['b', 'c'])
})

describe('a plan’s photo limit', () => {
  it('caps the ticks and says why', async () => {
    show(THAT_DAY, { room: 2 })
    await press(/^Select all/)
    expect(ticked()).toEqual(['a', 'b'])
    expect(tick('c')).toBeDisabled()
    expect(screen.getByText(PHOTO_LIMIT_NOTE)).toBeInTheDocument()
    fireEvent.click(tick('a'))
    expect(tick('c')).toBeEnabled()
    expect(screen.queryByText(PHOTO_LIMIT_NOTE)).toBeNull()
  })

  it('never sends more than fit when the room shrinks', async () => {
    const { again } = show(THAT_DAY, { room: 2 })
    fireEvent.click(tick('a'))
    fireEvent.click(tick('b'))
    again(entry(), 1)
    await press('Add 1 photo')
    expect(attach.mock.calls).toEqual([['e1', 'a']])
  })
})

describe('when something goes wrong', () => {
  it('keeps what was added, leaves the rest ticked and says how far it got', async () => {
    attach.mockResolvedValueOnce({}).mockRejectedValueOnce(new Error('No connection'))
    const { onChanged } = show(THAT_DAY)
    await press(/^Select all/)
    await press('Add 3 photos')
    expect(screen.getByRole('alert')).toHaveTextContent('Added 1 of 3. The rest are still ticked: try again.')
    expect(ticked()).toEqual(['b', 'c'])
    expect(onChanged).toHaveBeenCalledTimes(1)
    await press('Add 2 photos')
    expect(attach.mock.calls.map(([, id]) => id)).toEqual(['a', 'b', 'b', 'c'])
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a refusal by the plan is told in the plan’s words', async () => {
    attach.mockRejectedValue(new ApiError(403, 'tier_limit', 'tier_limit', { source: 'photo' }))
    show(THAT_DAY)
    fireEvent.click(tick('a'))
    await press('Add 1 photo')
    expect(screen.getByRole('alert')).toHaveTextContent(PHOTO_LIMIT_NOTE)
  })

  it('a photo deleted elsewhere is passed over and leaves the list', async () => {
    attach.mockRejectedValueOnce(new ApiError(404, 'photo_not_found', 'photo_not_found'))
    show(THAT_DAY)
    fireEvent.click(tick('a'))
    fireEvent.click(tick('b'))
    await press('Add 2 photos')
    expect(attach).toHaveBeenCalledTimes(2)
    expect(shown()).toEqual(['c'])
    expect(screen.getByRole('alert')).toHaveTextContent('1 photo is no longer in your library.')
  })

  it('added photos stay out of the list when the entry can’t be reloaded', async () => {
    getEntry.mockRejectedValue(new Error('down'))
    show(THAT_DAY)
    fireEvent.click(tick('a'))
    await press('Add 1 photo')
    expect(shown()).toEqual(['b', 'c'])
    expect(screen.getByRole('alert')).toHaveTextContent('Added. Reload the page to see them on the entry.')
  })
})

it('a day with ticks stays in view when a nearer day comes back', async () => {
  const own = photo('own', '2026-05-16')
  const { again } = show([own, photo('near', '2026-05-14'), photo('far', '2026-05-01')], { on: entry([own]) })
  fireEvent.click(tick('near'))
  again(entry())
  expect(shown()).toEqual(['own', 'near'])
  expect(ticked()).toEqual(['near'])
})

it('a tick does not sort the library again', () => {
  const sorted = jest.spyOn(photoDaysModule, 'photoDays')
  show(THAT_DAY)
  const before = sorted.mock.calls.length
  fireEvent.click(tick('a'))
  fireEvent.click(tick('b'))
  expect(ticked()).toEqual(['a', 'b'])
  expect(sorted).toHaveBeenCalledTimes(before)
  sorted.mockRestore()
})

describe('a request that never answers', () => {
  beforeEach(() => { jest.useFakeTimers() })
  afterEach(() => { jest.useRealTimers() })

  it('counts as failed after 20 seconds: what was added shows, the rest can be tried again', async () => {
    attach.mockResolvedValueOnce({}).mockImplementationOnce(() => new Promise(() => {}))
    const { onChanged } = show(THAT_DAY)
    await press(/^Select all/)
    await press('Add 3 photos')
    await act(async () => { await jest.advanceTimersByTimeAsync(19_000) })
    expect(screen.getByRole('button', { name: 'Adding…' })).toBeDisabled()
    await act(async () => { await jest.advanceTimersByTimeAsync(1_000) })
    await settle()
    expect(screen.getByRole('alert')).toHaveTextContent('Added 1 of 3.')
    expect(onChanged).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Add 2 photos' })).toBeEnabled()
  })
})

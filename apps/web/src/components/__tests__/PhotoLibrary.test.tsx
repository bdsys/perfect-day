import { act, createEvent, fireEvent, render, screen, within } from '@testing-library/react'
import { PhotoLibrary } from '../PhotoLibrary'
import { api, ApiError, type LibraryPhoto } from '../../lib/api'

const mockLightbox = jest.fn()
jest.mock('../PhotoLightbox', () => ({
  PhotoLightbox: (props: { photoIds: string[]; index: number }) => {
    mockLightbox(props)
    return <div role="dialog" aria-label="Photo" />
  },
}))
jest.mock('../PhotoThumbnail', () => ({
  PhotoThumbnail: ({ photoId }: { photoId: string }) => <span data-testid={`lib-${photoId}`} />,
}))
jest.mock('../../lib/api', () => ({
  ...jest.requireActual('../../lib/api'),
  api: { photoLibrary: { deleteAll: jest.fn(), places: jest.fn() }, photos: { attachToEntry: jest.fn() }, entries: { create: jest.fn(), get: jest.fn() } },
}))
const deleteAll = api.photoLibrary.deleteAll as jest.Mock

const photo = (id: string, day: string | null, over: Partial<LibraryPhoto> = {}): LibraryPhoto => ({
  id, mime_type: 'image/jpeg', bytes: 1, taken_at: day && new Date(`${day}T12:00:00`).toISOString(),
  lat: null, lon: null, source: 'upload', finalized_at: '', created_at: '', deleted_at: null, has_thumbnail: true,
  entries: 0, just_us: false, loose: false, date_changed: false, own_taken_at: null, ...over,
})
const PHOTOS = [photo('old', '2026-12-01'), photo('none', null), photo('b', '2026-12-14'), photo('a', '2026-12-14')]

function show(photos = PHOTOS) {
  const reload = jest.fn().mockResolvedValue(undefined)
  const { rerender } = render(<PhotoLibrary photos={photos} reload={reload} />)
  return { reload, again: (next: LibraryPhoto[]) => rerender(<PhotoLibrary photos={next} reload={reload} />) }
}
const tile = (id: string) => screen.getByTestId(`lib-${id}`).closest('button')!
const shown = () => screen.queryAllByTestId(/^lib-/).map((el) => el.dataset.testid!.slice(4))
const ticked = () => shown().filter((id) => tile(id).getAttribute('aria-pressed') === 'true')
const press = (name: string | RegExp) => act(async () => { fireEvent.click(screen.getByRole('button', { name })) })
const tap = (id: string) => act(async () => { fireEvent.click(tile(id), { detail: 1 }) })
/** A finger on the photo for *ms*, then up, then the click the browser makes of it. */
async function finger(id: string, ms: number, { dx = 0, dy = 0, type = 'touch' } = {}) {
  const at = (x: number, y: number) => ({ clientX: x, clientY: y, pointerType: type })
  const send = (name: 'pointerdown' | 'pointermove' | 'pointerup', x: number, y: number) => {
    // jsdom has no PointerEvent: a plain event with its fields.
    const e = new Event(name, { bubbles: true })
    Object.assign(e, at(x, y))
    fireEvent(tile(id), e)
  }
  await act(async () => {
    send('pointerdown', 50, 50)
    if (dx || dy) send('pointermove', 50 + dx, 50 + dy)
    jest.advanceTimersByTime(ms)
  })
  await act(async () => { send('pointerup', 50 + dx, 50 + dy) })
}

beforeEach(() => {
  jest.resetAllMocks()
  deleteAll.mockResolvedValue(undefined)
  ;(api.entries.get as jest.Mock).mockResolvedValue({ id: 'e1', status: 'published' })
})

describe('by day', () => {
  it('the newest day first, in the order they were taken, and "No date" last', () => {
    show([...PHOTOS, { ...photo('late', '2026-12-14'), taken_at: new Date('2026-12-14T20:00:00').toISOString() }])
    // Not the years in "Go to" or the filters, which are groups too.
    expect(screen.getAllByRole('group').filter((g) => g.classList.contains('photo-day')).map((g) => g.getAttribute('aria-label'))).toEqual([
      expect.stringContaining('December 14'), expect.stringContaining('December 1,'), 'No date',
    ])
    expect(shown()).toEqual(['b', 'a', 'late', 'old', 'none'])
  })

  it('an empty library says so and offers nothing to select', () => {
    show([])
    expect(screen.getByText('No photos yet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Select' })).toBeNull()
  })
})

describe('going back in time (Andrew, 2026-12-30)', () => {
  const LONG = [photo('new', '2026-12-14'), photo('b12', '2012-08-03'), photo('a10', '2010-06-02'), photo('b10', '2010-06-20'), photo('none', null)]
  const box = () => screen.getByRole('combobox', { name: 'Go to' })
  const went = jest.fn()
  // What jsdom can't do: how far down the page each month starts.
  let scrolled = 0
  const TOPS: Record<string, number> = { '2027-01': 200, '2026-12': 200, '2012-08': 1000, '2010-06': 2000, none: 2300 }
  beforeEach(() => {
    scrolled = 0
    HTMLElement.prototype.scrollIntoView = function () { went(this.dataset.month) }
    jest.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      return { top: (TOPS[this.dataset.month ?? ''] ?? 0) - scrolled } as DOMRect
    })
    Object.defineProperty(document.documentElement, 'scrollHeight', { configurable: true, value: 2800 })
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 800 })
  })
  afterEach(() => jest.restoreAllMocks())
  const scroll = (y: number) => act(async () => {
    scrolled = y
    Object.defineProperty(window, 'scrollY', { configurable: true, value: y })
    fireEvent.scroll(window)
  })

  // It looks once where it is when it opens. Wait for that: here nothing scrolls by itself, so
  // on a busy computer that look came after "Go to" and undid it. A browser has scrolled by then.
  const open = async (photos: LibraryPhoto[]) => {
    const shown = show(photos)
    await act(async () => { await new Promise((r) => requestAnimationFrame(r)) })
    return shown
  }

  it('lists the months that have photos, by year, with how many', async () => {
    await open(LONG)
    expect(within(box()).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'December 2026 (1)', 'August 2012 (1)', 'June 2010 (2)', 'No date (1)',
    ])
    expect(within(box()).getAllByRole('group').map((g) => g.getAttribute('label'))).toEqual(['2026', '2012', '2010'])
    expect(shown()).toHaveLength(5) // all of them: nothing waits behind "Show more"
    expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull()
  })

  it('goes there, and ticks stay ticked', async () => {
    await open(LONG)
    await press('Select')
    await tap('new')
    await act(async () => { fireEvent.change(box(), { target: { value: '2010-06' } }) })
    expect(went).toHaveBeenLastCalledWith('2010-06')
    await tap('a10')
    expect(ticked()).toEqual(['new', 'a10'])
  })

  it('says which month you are looking at', async () => {
    await open(LONG)
    expect(box()).toHaveValue('2026-12')
    await scroll(1100)
    expect(box()).toHaveValue('2012-08')
    await scroll(0)
    expect(box()).toHaveValue('2026-12')
  })

  it('a month at the very end can’t reach the top, and still is the one you chose', async () => {
    await open(LONG)
    await act(async () => { fireEvent.change(box(), { target: { value: 'none' } }) })
    await scroll(2000)
    expect(box()).toHaveValue('none')
    await scroll(1500)
    expect(box()).toHaveValue('2012-08')
  })

  it('looks again when the photos change', async () => {
    const { again } = await open(LONG)
    await scroll(1100)
    expect(box()).toHaveValue('2012-08')
    again(LONG.filter((p) => p.id !== 'b12')) // the only one of that month
    await act(async () => { await new Promise((r) => requestAnimationFrame(r)) })
    expect(box()).toHaveValue('2026-12') // 2010 starts further down
    await scroll(0)
    again([photo('newest', '2027-01-05'), ...LONG])
    await act(async () => { await new Promise((r) => requestAnimationFrame(r)) })
    expect(box()).toHaveValue('2027-01')
  })

  it('Tab goes on with that month’s photos, not back to the newest', async () => {
    await open(LONG)
    await act(async () => { fireEvent.change(box(), { target: { value: '2012-08' } }) })
    box().focus()
    fireEvent.keyDown(box(), { key: 'Tab' })
    expect(document.activeElement).toHaveAccessibleName(/^Select all: .*August 3, 2012/)
  })

  it('isn’t there for a single month', async () => {
    await open([photo('a', '2026-12-14'), photo('b', '2026-12-01')])
    expect(screen.queryByRole('combobox')).toBeNull()
  })
})

describe('opening', () => {
  it('a tap opens the photo; next and previous follow the page', async () => {
    show()
    await tap('old')
    expect(mockLightbox).toHaveBeenLastCalledWith(
      expect.objectContaining({ photoIds: ['b', 'a', 'old', 'none'], index: 2, day: '2026-12-01' }))
  })

  it('one that is deleted in another tab closes it', async () => {
    const { again } = show()
    await tap('old')
    again(PHOTOS.filter((p) => p.id !== 'old'))
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('selecting', () => {
  beforeEach(() => jest.useFakeTimers())
  afterEach(() => jest.useRealTimers())

  it('a long press selects, and does not open it too', async () => {
    show()
    await finger('a', 600)
    await tap('a') // the click that comes with lifting the finger
    expect(ticked()).toEqual(['a'])
    expect(mockLightbox).not.toHaveBeenCalled()
    expect(screen.getByText('1 selected')).toBeInTheDocument()
  })

  it.each([
    ['a scroll that starts on a photo', 600, { dy: 40 }],
    ['a short tap', 200, {}],
    ['a mouse held down', 600, { type: 'mouse' }],
  ])('%s selects nothing', async (_, ms, how) => {
    show()
    await finger('a', ms, how)
    expect(screen.queryByText(/selected/)).toBeNull()
  })

  it('a right click selects, and the browser’s own menu stays away', async () => {
    show()
    const menu = createEvent.contextMenu(tile('b'))
    await act(async () => { fireEvent(tile('b'), menu) })
    expect(menu.defaultPrevented).toBe(true)
    expect(ticked()).toEqual(['b'])
  })

  it('Android sends both for one long press: it is still ticked', async () => {
    show()
    await finger('a', 600)
    await act(async () => { fireEvent.contextMenu(tile('a')) })
    expect(ticked()).toEqual(['a'])
  })

  it('after that a tap ticks and unticks, and opens nothing', async () => {
    show()
    await press('Select')
    await tap('a')
    await tap('old')
    await tap('a')
    expect(ticked()).toEqual(['old'])
    expect(mockLightbox).not.toHaveBeenCalled()
  })

  it('by keyboard: Select, then Enter on a photo, also right after a long press', async () => {
    show()
    await finger('a', 600)
    await act(async () => { fireEvent.click(tile('b')) }) // a keyboard's click has no count
    expect(ticked()).toEqual(['b', 'a'])
  })

  it('a whole day at once, and Clear', async () => {
    show()
    const day = screen.getByRole('group', { name: /December 14/ })
    await act(async () => { fireEvent.click(within(day).getByRole('button', { name: /^Select all/ })) })
    expect(ticked()).toEqual(['b', 'a'])
    await act(async () => { fireEvent.click(within(day).getByRole('button', { name: /^Clear/ })) })
    expect(ticked()).toEqual([])
  })

  it.each(['Cancel', 'Escape'])('%s ends it, and a tap opens again', async (how) => {
    show()
    await press('Select')
    await tap('a')
    if (how === 'Cancel') await press('Cancel')
    else await act(async () => { fireEvent.keyDown(document.body, { key: 'Escape' }) })
    expect(screen.queryByText(/selected/)).toBeNull()
    await tap('a')
    expect(mockLightbox).toHaveBeenCalled()
  })

  it('a photo that is gone since is not counted', async () => {
    const { again } = show()
    await press('Select')
    await tap('a')
    await tap('old')
    again(PHOTOS.filter((p) => p.id !== 'old'))
    expect(screen.getByText('1 selected')).toBeInTheDocument()
  })
})

describe('Escape goes back one step, and never throws ticks away', () => {
  const esc = (el: Element = document.body) => act(async () => { fireEvent.keyDown(el, { key: 'Escape' }) })
  const places = api.photoLibrary.places as jest.Mock
  beforeEach(() => places.mockResolvedValue({ entries: [], diaries: [{ id: 'd1', name: 'Nora' }] }))

  it('closes an open question first, then ends selecting', async () => {
    show()
    await press('Select')
    await tap('a')
    await press('Delete')
    await esc()
    expect(screen.getByText('1 selected')).toBeInTheDocument()
    await esc()
    expect(screen.queryByText(/selected/)).toBeNull()
  })

  it('in a search box with words it is the box’s own', async () => {
    show()
    await press('Select')
    await tap('a')
    await press('Add to entry')
    const box = screen.getByRole('searchbox')
    fireEvent.change(box, { target: { value: 'zoo' } })
    await esc(box)
    expect(box).toBeInTheDocument()
  })

  it('does nothing while something is being done', async () => {
    let finish = () => {}
    deleteAll.mockReturnValue(new Promise<void>((done) => { finish = done }))
    show()
    await press('Select')
    await tap('a')
    await press('Delete')
    await press('Delete photo')
    await esc()
    expect(screen.getByRole('group', { name: 'Delete photos' })).toBeInTheDocument()
    await act(async () => finish())
    expect(screen.getByRole('status')).toHaveTextContent('Deleted 1 photo.')
  })
})

it('a new entry that got no photo is used again, also after going back', async () => {
  ;(api.photoLibrary.places as jest.Mock).mockResolvedValue({ entries: [], diaries: [{ id: 'd1', name: 'Nora' }] })
  ;(api.entries.create as jest.Mock).mockResolvedValue({ id: 'new' })
  ;(api.photos.attachToEntry as jest.Mock).mockRejectedValueOnce(new Error('offline')).mockResolvedValue({})
  show()
  await press('Select')
  await tap('a')
  await press('Add to entry')
  await press('New entry on December 14')
  await press('Back')
  await press('Add to entry')
  await press('New entry on December 14')
  expect(api.entries.create).toHaveBeenCalledTimes(1)
  expect(screen.getByRole('status')).toHaveTextContent('Added 1 photo to the new entry.')
})

it('says what was done at the bottom, in sight however far down you are, until it is closed', async () => {
  show()
  await press('Select')
  await tap('a')
  await press('Delete')
  await press('Delete photo')
  expect(screen.getByRole('status').closest('.photo-add-bar')).not.toBeNull()
  await press('Close')
  expect(screen.queryByRole('status')).toBeNull()
})

describe('deleting', () => {
  async function ask(photos: LibraryPhoto[]) {
    const shownWith = show(photos)
    await press('Select')
    for (const p of photos) await tap(p.id)
    await press('Delete')
    return shownWith
  }
  const on = (n: number, over = {}) => ({ entries: n, ...over })

  it.each([
    [[on(0)], 'Delete this photo? You can restore it for 30 days.'],
    [[on(1)], 'Delete this photo? It is on an entry, and comes off that too. You can restore it for 30 days.'],
    [[on(2)], 'Delete this photo? It is on 2 entries, and comes off those too. You can restore it for 30 days.'],
    [[on(0), on(0)], 'Delete 2 photos? You can restore them for 30 days.'],
    [[on(1), on(0)], 'Delete 2 photos? 1 of them is on an entry, and comes off that too. You can restore them for 30 days.'],
    [[on(3), on(0)], 'Delete 2 photos? 1 of them is on entries, and comes off those too. You can restore them for 30 days.'],
    [[on(1), on(2), on(0)], 'Delete 3 photos? 2 of them are on entries, and come off those too. You can restore them for 30 days.'],
    [[on(1), on(1)], 'Delete 2 photos? They are on entries, and come off those too. You can restore them for 30 days.'],
  ])('%j: %s', async (which, said) => {
    await ask(which.map((w, i) => photo(`p${i}`, '2026-12-14', w)))
    expect(screen.getByRole('group', { name: 'Delete photos' })).toHaveTextContent(said)
    expect(deleteAll).not.toHaveBeenCalled()
  })

  it('deletes them in one request, reloads, and says where they went', async () => {
    const { reload } = await ask([photo('p0', '2026-12-14'), photo('p1', '2026-12-14')])
    await press('Delete 2 photos')
    expect(deleteAll.mock.calls).toEqual([[['p0', 'p1']]])
    expect(reload).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('status')).toHaveTextContent('Deleted 2 photos. You’ll find them in Recently deleted.')
    expect(screen.getAllByRole('link', { name: 'Recently deleted' }).at(-1)).toHaveAttribute('href', '/photos/deleted')
    expect(screen.queryByText(/selected/)).toBeNull()
  })

  it('"Keep them" changes nothing, and they stay ticked', async () => {
    await ask([photo('p0', '2026-12-14')])
    await press('Keep it')
    expect(deleteAll).not.toHaveBeenCalled()
    expect(ticked()).toEqual(['p0'])
  })

  it('when it fails, none are gone and they stay ticked', async () => {
    deleteAll.mockRejectedValue(new ApiError(500, 'x', 'x'))
    await ask([photo('p0', '2026-12-14')])
    await press('Delete photo')
    expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t delete them. Nothing was deleted: try again.')
    expect(ticked()).toEqual(['p0'])
  })

  it('more than 200 says so before anything is sent', async () => {
    show(Array.from({ length: 201 }, (_, i) => photo(`p${i}`, '2026-12-14')))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Select all/ })) })
    await press('Delete')
    expect(screen.getByText('You can delete 200 at a time. Untick 1 to go on.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Delete 20/ })).toBeNull()
  })
})

it('shows the story of an entry that shares itself now that it has photos (row 169)', async () => {
  ;(api.photoLibrary.places as jest.Mock).mockResolvedValue({ entries: [], diaries: [{ id: 'd1', name: 'Nora' }] })
  ;(api.entries.create as jest.Mock).mockResolvedValue({ id: 'new' })
  ;(api.photos.attachToEntry as jest.Mock).mockResolvedValue({})
  ;(api.entries.get as jest.Mock).mockResolvedValue({
    id: 'new', title: 'Zoo', status: 'draft', body_markdown: 'Lions.',
    self_share: { state: 'scheduled', reason: null, shares_at: null, people: 2 },
  })
  show()
  await press('Select')
  await tap('a')
  await press('Add to entry')
  await press('New entry on December 14')
  expect(screen.getByRole('region', { name: 'Zoo' })).toHaveTextContent('Lions.')
  await press('Close')
  expect(screen.queryByRole('region', { name: 'Zoo' })).toBeNull()
})

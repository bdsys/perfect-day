/** The Photos page, step two (row 156): filters, dates, details, and large libraries. */
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { PhotoLibrary } from '../PhotoLibrary'
import { api, type LibraryPhoto } from '../../lib/api'

const mockDrawn = jest.fn()
const mockPrints = jest.fn()
jest.mock('../PhotoThumbnail', () => ({
  PhotoThumbnail: ({ photoId, print }: { photoId: string; print?: boolean }) => {
    mockDrawn(photoId)
    mockPrints(photoId, print)
    return <span data-testid={`lib-${photoId}`} />
  },
}))
let mockPrinting = false
jest.mock('../../lib/printing', () => ({ usePrinting: () => mockPrinting }))
jest.mock('../../lib/usePhotoBlob', () => ({ usePhotoBlob: () => ({ src: null, error: false }) }))
jest.mock('../../lib/api', () => ({
  ...jest.requireActual('../../lib/api'),
  api: { photoLibrary: { setDate: jest.fn(), ownDate: jest.fn(), entriesOf: jest.fn(), downloadTicket: jest.fn(), fetchZip: jest.fn() } },
}))
const setDate = api.photoLibrary.setDate as jest.Mock
const entriesOf = api.photoLibrary.entriesOf as jest.Mock

const photo = (id: string, day: string | null, over: Partial<LibraryPhoto> = {}): LibraryPhoto => ({
  id, mime_type: 'image/jpeg', bytes: 2_430_000, taken_at: day && new Date(`${day}T12:00:00`).toISOString(),
  lat: null, lon: null, source: 'upload', finalized_at: '', created_at: '', deleted_at: null, has_thumbnail: true,
  entries: 0, just_us: false, loose: false, date_changed: false, own_taken_at: null, ...over,
})
const PHOTOS = [photo('zoo', '2026-12-14', { entries: 1 }), photo('loose', '2026-12-14', { loose: true }), photo('none', null, { entries: 1 })]

const reload = jest.fn().mockResolvedValue(undefined)
function show(photos = PHOTOS) {
  const { rerender } = render(<PhotoLibrary photos={photos} reload={reload} />)
  return (next: LibraryPhoto[]) => rerender(<PhotoLibrary photos={next} reload={reload} />)
}
const shown = () => screen.queryAllByTestId(/^lib-/).map((el) => el.dataset.testid!.slice(4))
const press = (name: string | RegExp) => act(async () => { fireEvent.click(screen.getByRole('button', { name })) })
const tap = (id: string) => act(async () => { fireEvent.click(screen.getByTestId(`lib-${id}`).closest('button')!) })

beforeEach(() => {
  jest.clearAllMocks()
  mockPrinting = false
  setDate.mockResolvedValue(undefined)
  entriesOf.mockResolvedValue([])
})

describe('filters', () => {
  it('shows only the photos on no entry, or without a date, and all of them again', async () => {
    show()
    const row = screen.getByRole('group', { name: 'Show' })
    expect(within(row).getAllByRole('button').map((b) => b.textContent)).toEqual(['All', 'Not on an entry (1)', 'No date (1)'])
    expect(within(row).getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true')
    await press('Not on an entry (1)')
    expect(shown()).toEqual(['loose'])
    await press('No date (1)')
    expect(shown()).toEqual(['none'])
    await press('All')
    expect(shown()).toEqual(['zoo', 'loose', 'none'])
  })

  it('offers only what there is, and nothing when all is tidy', () => {
    const again = show([photo('zoo', '2026-12-14'), photo('none', null)])
    expect(screen.queryByRole('button', { name: /Not on an entry/ })).toBeNull()
    expect(screen.getByRole('button', { name: 'No date (1)' })).toBeInTheDocument()
    again([photo('zoo', '2026-12-14')])
    expect(screen.queryByRole('group', { name: 'Show' })).toBeNull()
  })

  it('when the last one is dealt with, all photos are back', async () => {
    const again = show()
    await press('No date (1)')
    again([PHOTOS[0], PHOTOS[1], photo('none', '2010-06-03')])
    expect(shown()).toEqual(['zoo', 'loose', 'none'])
  })

  it('and an old filter doesn’t come back by itself with the next such photo', async () => {
    const again = show()
    await press('No date (1)')
    again([PHOTOS[0], PHOTOS[1], photo('none', '2010-06-03')])
    again([...PHOTOS, photo('new', null)])
    expect(shown()).toEqual(['zoo', 'loose', 'none', 'new'])
  })

  it('unticks what it hides, so that nothing is deleted unseen', async () => {
    show()
    await press('Select')
    await tap('zoo')
    await tap('loose')
    await press('Not on an entry (1)')
    expect(screen.getByText('1 selected')).toBeInTheDocument()
    await press('All')
    expect(screen.getByText('1 selected')).toBeInTheDocument()
  })

  it('stays as it is while a question about the ticked photos is open', async () => {
    show()
    await press('Select')
    await tap('zoo')
    await press('Delete')
    expect(screen.getByRole('button', { name: 'No date (1)' })).toBeDisabled()
  })
})

describe('changing the date of several', () => {
  it('moves them, says so, and gets the library again', async () => {
    show()
    await press('Select')
    await tap('zoo')
    await tap('none')
    await press('Change date')
    fireEvent.change(screen.getByLabelText('Day'), { target: { value: '2010-06-03' } })
    await press('Change 2 dates')
    expect(setDate).toHaveBeenCalledWith(['zoo', 'none'], '2010-06-03', null)
    expect(screen.getByRole('status')).toHaveTextContent('Moved 2 photos to Thursday, June 3, 2010.')
    expect(reload).toHaveBeenCalledTimes(1)
    expect(screen.queryByText(/selected/)).toBeNull()
  })
})

it('downloads the ticked ones, and says so', async () => {
  ;(api.photoLibrary.downloadTicket as jest.Mock).mockResolvedValue({ ticket: 't' })
  show()
  await press('Select')
  await tap('zoo')
  await tap('none')
  await press('Download')
  await press('Download 2 photos')
  expect(api.photoLibrary.downloadTicket).toHaveBeenCalledWith(['zoo', 'none'])
  expect(screen.getByRole('status')).toHaveTextContent('Your zip file is on its way')
  expect(reload).not.toHaveBeenCalled() // nothing changed
  act(() => (api.photoLibrary.fetchZip as jest.Mock).mock.calls[0][1]())
  expect(screen.getByRole('alert')).toHaveTextContent('The download didn’t start.')
  expect(screen.queryByRole('status')).toBeNull()
})

describe('details of an open photo', () => {
  it('has its date changed there, and says so on the page too', async () => {
    const again = show()
    await press('No date (1)')
    await tap('none')
    await press('Details')
    await press('Change date')
    fireEvent.change(screen.getByLabelText('Day'), { target: { value: '2010-06-03' } })
    await act(async () => { fireEvent.click(within(screen.getByRole('group', { name: 'Change date' })).getByRole('button', { name: 'Change date' })) })
    expect(setDate).toHaveBeenCalledWith(['none'], '2010-06-03', null)
    again([PHOTOS[0], PHOTOS[1], photo('none', '2010-06-03', { entries: 1, date_changed: true })])
    expect(screen.getByRole('dialog', { name: 'Photo' })).toBeInTheDocument() // still open, now among all
    expect(screen.getAllByText('Moved to Thursday, June 3, 2010.').length).toBeGreaterThan(0)
  })
})

it('a photo that leaves the filter closes, and doesn’t open again by itself', async () => {
  const again = show([...PHOTOS, photo('none2', null)])
  await press('No date (2)')
  await tap('none')
  again([PHOTOS[0], PHOTOS[1], photo('none', '2010-06-03'), photo('none2', null)])
  expect(screen.queryByRole('dialog')).toBeNull()
  await press('All')
  expect(screen.queryByRole('dialog')).toBeNull()
})

describe('large libraries', () => {
  const many = (n: number, day: string) => Array.from({ length: n }, (_, i) => photo(`${day}-${i}`, day))

  it('a tick redraws its own day only', async () => {
    show([...many(3, '2026-12-14'), ...many(3, '2026-12-13')])
    await press('Select')
    mockDrawn.mockClear()
    await tap('2026-12-14-0')
    expect(new Set(mockDrawn.mock.calls.map(([id]) => id.slice(0, 10)))).toEqual(new Set(['2026-12-14']))
    // Another day, after it: with what is ticked by then.
    await tap('2026-12-13-0')
    expect(screen.getByText('2 selected')).toBeInTheDocument()
  })

  const printed = () => {
    const last = new Map<string, boolean | undefined>(mockPrints.mock.calls.map(([id, print]) => [id, print]))
    return [...last].filter(([, print]) => print !== false).map(([id]) => id)
  }

  it('prints at most 100 photos, and says so on paper', () => {
    const all = [...many(60, '2026-12-14'), ...many(60, '2026-12-13'), ...many(5, '2010-06-03')]
    const again = show(all)
    mockPrinting = true
    again([...all])
    expect(printed()).toHaveLength(100)
    expect(screen.getByText('100 of 125 photos, from December 2026 on.')).toHaveClass('print-only')
  })

  it('prints a library of 100 whole', () => {
    const all = many(100, '2026-12-14')
    const again = show(all)
    mockPrinting = true
    again([...all])
    expect(printed()).toHaveLength(100)
    expect(document.querySelector('.print-only')).toBeNull()
  })
})

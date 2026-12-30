import { act, fireEvent, render, screen } from '@testing-library/react'
import { DownloadPhotos } from '../DownloadPhotos'
import { api, ApiError, type LibraryPhoto } from '../../lib/api'
import * as save from '../../lib/savePhoto'

jest.mock('../../lib/api', () => ({
  ...jest.requireActual('../../lib/api'),
  api: { photoLibrary: { downloadTicket: jest.fn(), fetchZip: jest.fn() }, photos: { original: jest.fn() } },
}))
const downloadTicket = api.photoLibrary.downloadTicket as jest.Mock
const fetchZip = api.photoLibrary.fetchZip as jest.Mock
const original = api.photos.original as jest.Mock
const downloadFile = jest.spyOn(save, 'downloadFile').mockImplementation(() => {})

const photo = (id: string, over: Partial<LibraryPhoto> = {}): LibraryPhoto => ({
  id, mime_type: 'image/jpeg', bytes: 2_400_000, taken_at: new Date('2026-12-14T20:30:05').toISOString(),
  lat: null, lon: null, source: 'upload', finalized_at: '', created_at: '', deleted_at: null, has_thumbnail: true,
  entries: 0, just_us: false, loose: true, date_changed: false, own_taken_at: null, ...over,
})
const onBack = jest.fn()
const onDone = jest.fn()
const onProblem = jest.fn()
const show = (...photos: LibraryPhoto[]) => render(<DownloadPhotos photos={photos} onBack={onBack} onDone={onDone} onProblem={onProblem} />)
const press = (name: string | RegExp) => act(async () => { fireEvent.click(screen.getByRole('button', { name })) })

const share = jest.fn()
function device(agent: string, can = true) {
  Object.defineProperty(navigator, 'userAgent', { configurable: true, value: agent })
  Object.defineProperty(navigator, 'share', { configurable: true, value: share })
  Object.defineProperty(navigator, 'canShare', { configurable: true, value: () => can })
}
const COMPUTER = 'Mozilla/5.0 (Windows NT 10.0)'
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X)'

beforeEach(() => {
  jest.clearAllMocks()
  device(COMPUTER)
  downloadTicket.mockResolvedValue({ ticket: 'secret' })
  original.mockImplementation(async (id: string) => new Blob([id], { type: 'image/jpeg' }))
  share.mockResolvedValue(undefined)
})

it('says how much it is and what is in the files, before anything starts', () => {
  show(photo('a'), photo('b', { mime_type: 'image/heic' }))
  expect(screen.getByText('2 photos, 4.8 MB.')).toBeInTheDocument()
  expect(screen.getByText('These are your original files. Many say where and when they were taken.')).toBeInTheDocument()
  expect(screen.getByText('1 is a HEIC file, as iPhones make them. Some computers need an extra program to open those.')).toBeInTheDocument()
  expect(downloadTicket).not.toHaveBeenCalled()
})

it('says that a date changed here isn’t in the photo itself', () => {
  const { unmount } = show(photo('a', { date_changed: true }), photo('b'))
  expect(screen.getByText('You changed the date of 1. The new date is in the file’s name; the photo itself still says the old one.')).toBeInTheDocument()
  unmount()
  show(photo('b'))
  expect(screen.queryByText(/You changed the date/)).toBeNull()
})

it('several: a zip file, fetched with a ticket', async () => {
  show(photo('a'), photo('b'))
  expect(screen.queryByText(/HEIC/)).toBeNull()
  await press('Download 2 photos')
  expect(downloadTicket).toHaveBeenCalledWith(['a', 'b'])
  expect(fetchZip).toHaveBeenCalledWith('secret', expect.any(Function))
  expect(onProblem).not.toHaveBeenCalled()
  fetchZip.mock.calls[0][1]() // an answer that wasn’t a file, after all
  expect(onProblem).toHaveBeenCalledWith('The download didn’t start. Tick the photos and try again.')
  expect(onDone).toHaveBeenCalledWith('Your zip file is on its way: look in your downloads.')
})

it('one: the photo itself', async () => {
  show(photo('a'))
  await press('Download photo')
  expect(original).toHaveBeenCalledWith('a')
  expect(downloadTicket).not.toHaveBeenCalled()
  expect(downloadFile.mock.calls[0][0].name).toBe('photo-2026-12-14.jpg')
  expect(onDone).toHaveBeenCalledWith('Downloaded 1 photo.')
})

it.each([
  ['download_running', 'Another download of yours is still running. Try again when it is done.'],
  ['not_found', 'Some of these photos aren’t in your library any more.'],
  ['other', 'The download didn’t start. Try again.'],
])('says why it didn’t start: %s', async (code, said) => {
  downloadTicket.mockRejectedValue(new ApiError(409, code, code))
  show(photo('a'), photo('b'))
  await press('Download 2 photos')
  expect(screen.getByRole('alert')).toHaveTextContent(said)
  expect(onDone).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Download 2 photos' })).toBeEnabled()
})

it('200 at a time', () => {
  show(...Array.from({ length: 201 }, (_, i) => photo(`p${i}`)))
  expect(screen.getByText('You can download 200 at a time. Untick 1 to go on.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^Download/ })).toBeNull()
})

describe('on an iPhone', () => {
  beforeEach(() => device(IPHONE))

  it('gets them first, then a tap opens the share sheet with all of them', async () => {
    show(photo('a'), photo('b'))
    await press('Save to Photos')
    // Its sheet opens only right after a tap, and getting them took longer.
    expect(share).not.toHaveBeenCalled()
    await press('Ready: save 2 photos')
    expect(share.mock.calls[0][0].files.map((f: File) => f.name)).toEqual(['photo-2026-12-14.jpg', 'photo-2026-12-14.jpg'])
    expect(original).toHaveBeenCalledTimes(2)
  })

  it('says how far it is, and Back stops it', async () => {
    let next = () => {}
    original.mockImplementation(() => new Promise((r) => { next = () => r(new Blob(['x'], { type: 'image/jpeg' })) }))
    const { unmount } = show(photo('a'), photo('b'), photo('c'))
    await press('Save to Photos')
    expect(screen.getByRole('status')).toHaveTextContent('Getting photo 1 of 3…')
    await act(async () => next())
    expect(screen.getByRole('status')).toHaveTextContent('Getting photo 2 of 3…')
    await press('Back')
    expect(onBack).toHaveBeenCalled()
    unmount()
    await act(async () => next())
    expect(original).toHaveBeenCalledTimes(2)
  })

  it('closing the sheet is no problem; it can be opened again', async () => {
    share.mockRejectedValue(Object.assign(new Error(), { name: 'AbortError' }))
    show(photo('a'))
    await press('Save to Photos')
    await press('Ready: save 1 photo')
    expect(screen.queryByRole('alert')).toBeNull()
    await press('Ready: save 1 photo')
    expect(share).toHaveBeenCalledTimes(2)
  })

  it('a zip file is there too, and is all there is for more than 20', async () => {
    const { unmount } = show(photo('a'), photo('b'))
    await press('Download as a zip file')
    expect(fetchZip).toHaveBeenCalledWith('secret', expect.any(Function))
    unmount()
    show(...Array.from({ length: 21 }, (_, i) => photo(`p${i}`)))
    expect(screen.queryByRole('button', { name: 'Save to Photos' })).toBeNull()
    expect(screen.getByText('Up to 20 photos and 200 MB at a time can go straight to Photos. A zip file goes to Files.')).toBeInTheDocument()
  })

  it('not straight to Photos when they are too much for its memory', () => {
    show(...Array.from({ length: 5 }, (_, i) => photo(`p${i}`, { bytes: 45_000_000 })))
    expect(screen.queryByRole('button', { name: 'Save to Photos' })).toBeNull()
    expect(screen.getByText('Up to 20 photos and 200 MB at a time can go straight to Photos. A zip file goes to Files.')).toBeInTheDocument()
  })

  it('a sheet that won’t take them: the zip file is left', async () => {
    show(photo('a'), photo('b'))
    device(IPHONE, false)
    await press('Save to Photos')
    expect(screen.getByRole('alert')).toHaveTextContent('These can’t go straight to Photos. Download the zip file instead.')
  })

  it('one that can’t be got', async () => {
    original.mockRejectedValue(new Error('offline'))
    show(photo('a'), photo('b'))
    await press('Save to Photos')
    expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t get the photos. Try again.')
  })
})

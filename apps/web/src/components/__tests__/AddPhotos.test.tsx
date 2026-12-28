import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import { AddPhotos } from '../AddPhotos'
import { api, ApiError, type Entry, type Photo } from '../../lib/api'
import { PHOTO_LIMIT_NOTE, STORAGE_FULL_NOTE, STORAGE_NEAR_FULL_NOTE } from '../../lib/plan'

jest.mock('../PhotoThumbnail', () => ({
  PhotoThumbnail: ({ photoId }: { photoId: string }) => <span data-testid={`lib-${photoId}`}>thumb {photoId}</span>,
}))
jest.mock('../../lib/api', () => {
  const actual = jest.requireActual('../../lib/api')
  return {
    ...actual,
    api: {
      entries: { get: jest.fn() },
      photos: { upload: jest.fn(), findUpload: jest.fn(), listForUser: jest.fn(), attachToEntry: jest.fn(), storageForEntry: jest.fn() },
    },
  }
})

const upload = api.photos.upload as jest.Mock
const listForUser = api.photos.listForUser as jest.Mock
const attach = api.photos.attachToEntry as jest.Mock
const getEntry = api.entries.get as jest.Mock
const storageFor = api.photos.storageForEntry as jest.Mock

function photo(id: string): Photo {
  return { id, mime_type: 'image/jpeg', bytes: 1, taken_at: null, lat: null, lon: null, source: 'upload',
    finalized_at: '', created_at: '', deleted_at: null, has_thumbnail: true }
}
function entry(over: Partial<Entry> = {}): Entry {
  return {
    id: 'e1', diary_id: 'd1', entry_date: '2026-05-16', entry_end_date: null, title: 'T',
    body_markdown: 'B', body_source: 'user', flagged_tokens: null, status: 'draft',
    created_by: 'manual', creation_source: 'manual', published_at: null, deleted_at: null,
    created_at: '', updated_at: '', events: [], rule_matches: [], last_generation: null,
    photos: [], enrichments: [], suggestion: null, tz_override: null, can_edit: true, location: null,
    ...over,
  } as Entry
}
const file = (n: string) => new File(['x'], n, { type: 'image/jpeg' })

async function open(e = entry(), onChanged = jest.fn()) {
  const utils = render(<AddPhotos entry={e} onChanged={onChanged} />)
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: /add photos/i })) })
  return { ...utils, onChanged }
}
const input = () => document.querySelector('input[type="file"]') as HTMLInputElement

beforeEach(() => {
  jest.resetAllMocks()
  listForUser.mockResolvedValue([])
  attach.mockResolvedValue(photo('x'))
  getEntry.mockResolvedValue(entry())
  storageFor.mockResolvedValue({ near_full: false, full: false })
})

it.each([
  [{ near_full: false, full: false }, null],
  [{ near_full: true, full: false }, STORAGE_NEAR_FULL_NOTE],
  [{ near_full: true, full: true }, STORAGE_FULL_NOTE],
])('photo storage %j', async (room, note) => {
  storageFor.mockResolvedValue(room)
  await open()
  expect(storageFor).toHaveBeenCalledWith('e1')
  for (const text of [STORAGE_NEAR_FULL_NOTE, STORAGE_FULL_NOTE]) {
    expect(screen.queryAllByText(text)).toHaveLength(text === note ? 1 : 0)
  }
  // Never locked: the person can still choose, and the server has the last word.
  expect(input()).toBeEnabled()
})

it('photos can be added when the storage cannot be read', async () => {
  storageFor.mockRejectedValue(new Error('down'))
  upload.mockResolvedValue(photo('a'))
  await open()
  await act(async () => { fireEvent.change(input(), { target: { files: [file('a.jpg')] } }) })
  await waitFor(() => expect(attach).toHaveBeenCalledWith('e1', 'a'))
  expect(upload).toHaveBeenCalledWith(expect.any(File), expect.any(Function), expect.objectContaining({ entryId: 'e1' }))
})

it.each([
  [true, false, 'Already in your library. Added to this entry.'],
  [true, true, 'Already on this entry'],
  [false, false, 'Added'],
  [undefined, undefined, 'Added'], // an API of before the release
])('had it: %s, on the entry: %s', async (had, there, says) => {
  upload.mockResolvedValue({ ...photo('a'), already_in_library: had })
  attach.mockResolvedValue({ ...photo('a'), already_on_entry: there })
  await open()
  await act(async () => { fireEvent.change(input(), { target: { files: [file('a.jpg')] } }) })
  expect(await screen.findByText(says)).toBeInTheDocument()
  expect(attach).toHaveBeenCalledWith('e1', 'a')
})

it('uploads several files three at a time', async () => {
  const resolvers: Array<(p: Photo) => void> = []
  let pending = 0
  let maxPending = 0
  upload.mockImplementation(() => new Promise<Photo>((res) => {
    pending++; maxPending = Math.max(maxPending, pending)
    resolvers.push((p) => { pending--; res(p) })
  }))
  await open()
  await act(async () => {
    fireEvent.change(input(), { target: { files: [1, 2, 3, 4, 5].map((n) => file(`f${n}.jpg`)) } })
  })
  expect(upload).toHaveBeenCalledTimes(3)
  await act(async () => { resolvers[0](photo('p1')) })
  await waitFor(() => expect(upload).toHaveBeenCalledTimes(4))
  for (let i = 1; i < 5; i++) {
    await waitFor(() => expect(resolvers.length).toBeGreaterThan(i))
    await act(async () => { resolvers[i](photo(`p${i + 1}`)) })
  }
  await waitFor(() => expect(upload).toHaveBeenCalledTimes(5))
  expect(maxPending).toBe(3)
  await waitFor(() => expect(attach).toHaveBeenCalledTimes(5))
  await waitFor(() => expect(getEntry).toHaveBeenCalledTimes(1))
})

it('a failed file shows its name and Try again re-uploads only it', async () => {
  upload.mockImplementation((f: File) =>
    f.name === 'bad.jpg' ? Promise.reject(new ApiError(415, 'unsupported_mime', 'unsupported_mime')) : Promise.resolve(photo('ok')))
  await open()
  await act(async () => {
    fireEvent.change(input(), { target: { files: [file('good.jpg'), file('bad.jpg')] } })
  })
  await screen.findByText("This file isn't a photo we can use.")
  expect(screen.queryByText(/unsupported_mime/)).toBeNull()
  expect(screen.getByText('bad.jpg')).toBeInTheDocument()
  expect(upload).toHaveBeenCalledTimes(2)
  upload.mockResolvedValue(photo('ok2'))
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: /try again/i })) })
  await waitFor(() => expect(upload).toHaveBeenCalledTimes(3))
  expect((upload.mock.calls[2][0] as File).name).toBe('bad.jpg')
})

it('an upload refused at the photo limit shows the plan note, never the raw code', async () => {
  upload.mockRejectedValue(new ApiError(403, 'tier_limit', 'tier_limit', { source: 'photo' }))
  await open()
  await act(async () => { fireEvent.change(input(), { target: { files: [file('a.jpg')] } }) })
  expect((await screen.findAllByText(PHOTO_LIMIT_NOTE)).length).toBeGreaterThan(0)
  expect(screen.queryByText(/tier_limit/)).toBeNull()
})

it('an interrupted upload says it goes again by itself and frees its slot', async () => {
  upload.mockImplementation((f: File) =>
    f.name === 'slow.jpg' ? Promise.reject(new Error('upload network error'))
      : f.name === 'next.jpg' ? Promise.resolve(photo('n')) : new Promise<Photo>(() => {}))
  await open()
  // Two uploads stay open, so slow.jpg is the third of MAX_CONCURRENT (3) and next.jpg waits for its slot.
  await act(async () => {
    fireEvent.change(input(), { target: { files: [file('a.jpg'), file('b.jpg'), file('slow.jpg'), file('next.jpg')] } })
  })
  await screen.findByText('Interrupted. Trying again soon.')
  await waitFor(() => expect(upload).toHaveBeenCalledTimes(4))
  expect(screen.queryByRole('alert')).toBeNull()
})

it('Try again after an attach failure re-attaches without re-uploading', async () => {
  upload.mockResolvedValue(photo('p1'))
  attach.mockRejectedValueOnce(new Error('boom'))
  await open()
  await act(async () => { fireEvent.change(input(), { target: { files: [file('a.jpg')] } }) })
  await screen.findByRole('alert')
  attach.mockResolvedValue(photo('p1'))
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: /try again/i })) })
  await waitFor(() => expect(attach).toHaveBeenCalledTimes(2))
  expect(upload).toHaveBeenCalledTimes(1)
  expect(attach).toHaveBeenLastCalledWith('e1', 'p1')
})

it('Try again after photo_not_found re-uploads', async () => {
  upload.mockResolvedValue(photo('p1'))
  attach.mockRejectedValueOnce(new ApiError(404, 'photo_not_found', 'photo_not_found'))
  await open()
  await act(async () => { fireEvent.change(input(), { target: { files: [file('a.jpg')] } }) })
  await screen.findByRole('alert')
  upload.mockResolvedValue(photo('p2'))
  attach.mockResolvedValue(photo('p2'))
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: /try again/i })) })
  await waitFor(() => expect(attach).toHaveBeenLastCalledWith('e1', 'p2'))
  expect(upload).toHaveBeenCalledTimes(2)
})

it('Try again after an entry not_found keeps the photo and does not re-upload', async () => {
  upload.mockResolvedValue(photo('p1'))
  attach.mockRejectedValueOnce(new ApiError(404, 'not_found', 'not_found'))
  await open()
  await act(async () => { fireEvent.change(input(), { target: { files: [file('a.jpg')] } }) })
  await screen.findByRole('alert')
  attach.mockResolvedValue(photo('p1'))
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: /try again/i })) })
  await waitFor(() => expect(attach).toHaveBeenCalledTimes(2))
  expect(upload).toHaveBeenCalledTimes(1)
})

it('library is asked for photos near the entry date and hides attached ones', async () => {
  listForUser.mockResolvedValue([photo('a'), photo('b')])
  await open(entry({ photos: [photo('a')] }))
  expect(listForUser).toHaveBeenCalledWith('2026-05-16')
  await screen.findByTestId('lib-b')
  expect(screen.queryByTestId('lib-a')).toBeNull()
})

it('attaching from the library keeps the panel open', async () => {
  listForUser.mockResolvedValue([photo('b')])
  const { onChanged } = await open()
  await act(async () => { fireEvent.click((await screen.findByTestId('lib-b')).closest('button')!) })
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add 1 photo' })) })
  await waitFor(() => expect(attach).toHaveBeenCalledWith('e1', 'b'))
  await waitFor(() => expect(onChanged).toHaveBeenCalled())
  expect(screen.getByText(/from this phone/i)).toBeInTheDocument()
})

describe('readable upload errors', () => {
  const cases: Array<[string, unknown, string]> = [
    ['413 code', new ApiError(413, 'size_exceeds_limit', 'size_exceeds_limit'), 'This photo is over 50 MB.'],
    ['proxy 413', new ApiError(413, 'HTTP 413'), 'This photo is over 50 MB.'],
    ['415', new ApiError(415, 'unsupported_mime', 'unsupported_mime'), "This file isn't a photo we can use."],
    ['401', new ApiError(401, 'unauthorized'), "You've been signed out. Sign in again and try."],
    ['network', new Error('upload network error'), 'Interrupted. Trying again soon.'],
    ['other', new Error('boom'), "Couldn't add this photo."],
  ]
  it.each(cases)('%s', async (_n, err, text) => {
    upload.mockRejectedValue(err)
    await open()
    await act(async () => { fireEvent.change(input(), { target: { files: [file('a.jpg')] } }) })
    expect(await screen.findByText(text)).toBeInTheDocument()
  })

  it('a file over 50 MB is refused without uploading', async () => {
    await open()
    const big = new File(['x'], 'big.jpg', { type: 'image/jpeg' })
    Object.defineProperty(big, 'size', { value: 52428801 })
    await act(async () => { fireEvent.change(input(), { target: { files: [big] } }) })
    expect(await screen.findByText('This photo is over 50 MB.')).toBeInTheDocument()
    expect(upload).not.toHaveBeenCalled()
  })
})

describe('shared upload pool', () => {
  it('two picks back-to-back never exceed 3 pending, and a failure mid-queue does not stall', async () => {
    const pendingRes: Array<{ name: string; ok: (p: Photo) => void; fail: (e: Error) => void }> = []
    let pending = 0
    let max = 0
    upload.mockImplementation((f: File) => new Promise<Photo>((ok, fail) => {
      pending++; max = Math.max(max, pending)
      pendingRes.push({ name: f.name, ok: (p) => { pending--; ok(p) }, fail: (e) => { pending--; fail(e) } })
    }))
    await open()
    await act(async () => { fireEvent.change(input(), { target: { files: ['a', 'b', 'c', 'd'].map((n) => file(n)) } }) })
    await act(async () => { fireEvent.change(input(), { target: { files: ['e', 'f'].map((n) => file(n)) } }) })
    expect(upload).toHaveBeenCalledTimes(3)
    await act(async () => { pendingRes[0].fail(new Error('boom')) })
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(4))
    for (let i = 1; i < 6; i++) {
      await waitFor(() => expect(pendingRes.length).toBeGreaterThan(i))
      await act(async () => { pendingRes[i].ok(photo(`p${i}`)) })
    }
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(6))
    expect(max).toBe(3)
    await waitFor(() => expect(getEntry).toHaveBeenCalledTimes(1))
  })

  it('Try again clicks share the same cap', async () => {
    let pending = 0
    let max = 0
    upload.mockRejectedValue(new Error('boom'))
    await open()
    await act(async () => { fireEvent.change(input(), { target: { files: ['a', 'b', 'c', 'd'].map((n) => file(n)) } }) })
    await screen.findAllByRole('button', { name: /try again/i })
    expect(screen.getAllByRole('button', { name: /try again/i })).toHaveLength(4)
    upload.mockImplementation(() => new Promise<Photo>(() => { pending++; max = Math.max(max, pending) }))
    await act(async () => {
      screen.getAllByRole('button', { name: /try again/i }).forEach((b) => fireEvent.click(b))
    })
    expect(max).toBe(3)
  })
})

it('a double tap on Try again while every slot is busy uploads the photo once', async () => {
  const held: Record<string, Array<(p: Photo) => void>> = {}
  let failA = true
  upload.mockImplementation((f: File) => {
    if (f.name === 'a.jpg' && failA) { failA = false; return Promise.reject(new Error('boom')) }
    return new Promise<Photo>((res) => { (held[f.name] ??= []).push(res) })
  })
  await open()
  await act(async () => {
    fireEvent.change(input(), { target: { files: ['a', 'b', 'c', 'd'].map((n) => file(`${n}.jpg`)) } })
  })
  // a failed, so b, c and d now hold all three slots.
  const retry = await screen.findByRole('button', { name: /try again/i })
  expect(upload).toHaveBeenCalledTimes(4)
  await act(async () => { fireEvent.click(retry); fireEvent.click(retry) })
  expect(screen.queryByRole('button', { name: /try again/i })).toBeNull()
  expect(upload).toHaveBeenCalledTimes(4)
  await act(async () => { held['b.jpg'][0](photo('pb')) })
  await waitFor(() => expect(upload).toHaveBeenCalledTimes(5))
  await act(async () => { held['a.jpg'][0](photo('pa')) })
  await act(async () => { held['c.jpg'][0](photo('pc')); held['d.jpg'][0](photo('pd')) })
  await waitFor(() => expect(getEntry).toHaveBeenCalled())
  expect(upload).toHaveBeenCalledTimes(5)
  expect(upload.mock.calls.filter((c) => (c[0] as File).name === 'a.jpg')).toHaveLength(2)
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getAllByText('Added')).toHaveLength(4)
})

describe('room', () => {
  it('with room 1 the file input takes one file', async () => {
    render(<AddPhotos entry={entry()} onChanged={jest.fn()} room={1} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /add photos/i })) })
    expect(input()).not.toHaveAttribute('multiple')
  })

  it('with room null the file input takes several', async () => {
    render(<AddPhotos entry={entry()} onChanged={jest.fn()} room={null} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /add photos/i })) })
    expect(input()).toHaveAttribute('multiple')
  })

  it('with room 0 the controls are disabled and the photo note shows', () => {
    render(<AddPhotos entry={entry()} onChanged={jest.fn()} room={0} />)
    const btn = screen.getByRole('button', { name: /add photos/i })
    expect(btn).toBeDisabled()
    expect(screen.getByText('Free plan: 1 photo per entry.')).toBeInTheDocument()
    expect(document.getElementById(btn.getAttribute('aria-describedby')!)).toHaveTextContent('Free plan: 1 photo per entry.')
  })
})

describe('row 61: behaviour kept through the React Compiler lint rules', () => {
  it('a library error clears when the panel is opened again', async () => {
    listForUser.mockRejectedValueOnce(new Error('Library is down'))
    await open()
    expect(await screen.findByText('Library is down')).toBeInTheDocument()
    const toggle = screen.getByRole('button', { name: /add photos/i })
    await act(async () => { fireEvent.click(toggle) }) // close
    listForUser.mockResolvedValueOnce([photo('b')])
    await act(async () => { fireEvent.click(toggle) }) // open again
    await screen.findByTestId('lib-b')
    expect(screen.queryByText('Library is down')).toBeNull()
  })

  it('when uploads finish, the newest onChanged gets the refreshed entry', async () => {
    let finish!: (p: Photo) => void
    upload.mockImplementation(() => new Promise<Photo>((res) => { finish = res }))
    const first = jest.fn()
    const second = jest.fn()
    const { rerender } = await open(entry(), first)
    await act(async () => { fireEvent.change(input(), { target: { files: [file('a.jpg')] } }) })
    rerender(<AddPhotos entry={entry({ title: 'Renamed' })} onChanged={second} />)
    await act(async () => { finish(photo('p1')) })
    await waitFor(() => expect(second).toHaveBeenCalledTimes(1))
    expect(first).not.toHaveBeenCalled()
    expect(getEntry).toHaveBeenCalledWith('e1')
  })
})

describe('row 91: the Google Photos button sits at the top, under "From this phone"', () => {
  async function openWithGoogle() {
    listForUser.mockResolvedValue([photo('lib1')])
    render(
      <AddPhotos
        entry={entry()}
        onChanged={jest.fn()}
        googlePhotos={<button type="button">Search Google Photos for 16 May 2026</button>}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Add photos' }))
    await screen.findByRole('group', { name: 'From your library' })
  }
  const before = (a: Node, b: Node) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)

  it('is inside the "From this phone" group, above the file chooser', async () => {
    await openWithGoogle()
    const phone = screen.getByRole('group', { name: 'From this phone' })
    const google = screen.getByRole('button', { name: 'Search Google Photos for 16 May 2026' })
    expect(phone).toContainElement(google)
    expect(before(google, screen.getByLabelText('Choose photos'))).toBe(true)
  })

  it('comes before the library grid', async () => {
    await openWithGoogle()
    const google = screen.getByRole('button', { name: 'Search Google Photos for 16 May 2026' })
    expect(before(google, screen.getByRole('group', { name: 'From your library' }))).toBe(true)
  })

  it('keeps its screen-reader group label', async () => {
    await openWithGoogle()
    expect(screen.getByRole('group', { name: 'From Google Photos' })).toContainElement(
      screen.getByRole('button', { name: 'Search Google Photos for 16 May 2026' }),
    )
  })

  it('without the slot, there is no Google Photos group', async () => {
    listForUser.mockResolvedValue([])
    render(<AddPhotos entry={entry()} onChanged={jest.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Add photos' }))
    await screen.findByRole('group', { name: 'From your library' })
    expect(screen.queryByRole('group', { name: 'From Google Photos' })).toBeNull()
  })
})

describe('closing the panel (row 146)', () => {
  const toggle = () => act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add photos' })) })
  const tick = async (id: string) => {
    const found = (await screen.findByTestId(`lib-${id}`)).closest('button')!
    await act(async () => { fireEvent.click(found) })
  }

  it('keeps the ticks', async () => {
    listForUser.mockResolvedValue([photo('b')])
    await open()
    await tick('b')
    await toggle()
    expect(screen.queryByRole('group', { name: 'From your library' })).toBeNull()
    await toggle()
    expect(screen.getByRole('button', { name: 'Add 1 photo' })).toBeInTheDocument()
  })

  it('opens again by itself when adding goes wrong', async () => {
    let fail!: (e: Error) => void
    attach.mockImplementation(() => new Promise((_, no) => { fail = no }))
    listForUser.mockResolvedValue([photo('b')])
    await open()
    await tick('b')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add 1 photo' })) })
    await toggle()
    expect(screen.queryByRole('group', { name: 'From your library' })).toBeNull()
    await act(async () => { fail(new Error('No connection')) })
    expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t add them.')
  })
})

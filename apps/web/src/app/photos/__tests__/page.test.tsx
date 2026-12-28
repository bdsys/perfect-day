import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import UserPhotosPage from '../page'
import { api, ApiError, type Photo, type PhotoStorage } from '@/lib/api'

// Row 104: the Photos page takes several photos from one pick, like an entry's "Add photos".

jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null }))
const mockReplace = jest.fn()
let mockAuth: { user: { id: string } | null; loading: boolean } = { user: { id: 'u1' }, loading: false }
let mockSearch = new URLSearchParams('')
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: jest.fn() }),
  useSearchParams: () => mockSearch,
}))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))
const mockLightbox = jest.fn()
jest.mock('@/components/PhotoLightbox', () => ({ PhotoLightbox: (props: unknown) => { mockLightbox(props); return null } }))
jest.mock('@/components/PhotoThumbnail', () => ({
  PhotoThumbnail: ({ photoId, onClick }: { photoId: string; onClick?: () => void }) => (
    <span data-testid={`thumb-${photoId}`} onClick={onClick} />
  ),
}))
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      auth: { myPlan: jest.fn() },
      photos: { upload: jest.fn(), findUpload: jest.fn(), listForUser: jest.fn(), delete: jest.fn(), attachToEntry: jest.fn() },
      integrations: { list: jest.fn(), getGoogleAuthUrl: jest.fn() },
      photoImports: { listForLibrary: jest.fn(), createForLibrary: jest.fn(), cancel: jest.fn(), dismiss: jest.fn() },
    },
  }
})

const upload = api.photos.upload as jest.Mock
const listForUser = api.photos.listForUser as jest.Mock
const attach = api.photos.attachToEntry as jest.Mock
const myPlan = api.auth.myPlan as jest.Mock
const storage = (over: Partial<PhotoStorage> = {}): PhotoStorage => ({
  used_bytes: 400_000_000, limit_bytes: 3_000_000_000, photos: 183, near_full: false, full: false, ...over,
})

function photo(id: string): Photo {
  return { id, mime_type: 'image/jpeg', bytes: 1, taken_at: null, lat: null, lon: null, source: 'upload',
    finalized_at: '', created_at: '', deleted_at: null, has_thumbnail: true }
}
const file = (n: string, size = 1) => {
  const f = new File(['x'], n, { type: 'image/jpeg' })
  if (size !== 1) Object.defineProperty(f, 'size', { value: size })
  return f
}
const input = () => document.querySelector('input[type="file"]') as HTMLInputElement

async function renderPage() {
  render(<UserPhotosPage />)
  await waitFor(() => expect(listForUser).toHaveBeenCalledTimes(1))
}
async function pick(files: File[]) {
  await act(async () => { fireEvent.change(input(), { target: { files } }) })
}

beforeEach(() => {
  jest.resetAllMocks()
  mockAuth = { user: { id: 'u1' }, loading: false }
  mockSearch = new URLSearchParams('')
  listForUser.mockResolvedValue([])
  myPlan.mockResolvedValue({ storage: storage() })
  ;(api.integrations.list as jest.Mock).mockResolvedValue([
    { provider: 'google', scopes_granted: [], revoked: false, expires_at: null, google_email: null, google_name: null, photos: true },
  ])
  ;(api.photoImports.listForLibrary as jest.Mock).mockResolvedValue([])
})

describe('photo storage', () => {
  it('says how much is used, and nothing more while there is room', async () => {
    await renderPage()
    expect(await screen.findByText('You use 0.4 GB of 3 GB, about 180 photos.')).toBeInTheDocument()
  })

  it.each([
    [{ near_full: true }, /almost full/],
    [{ near_full: true, full: true }, /Photo storage is full\. Everything already here stays/],
  ])('%j has a gentle note, and Upload still works', async (over, text) => {
    myPlan.mockResolvedValue({ storage: storage(over) })
    await renderPage()
    expect(await screen.findByText(text)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Upload photos' })).toBeEnabled()
  })

  it('shows the photos when the use cannot be read', async () => {
    myPlan.mockRejectedValue(new Error('down'))
    listForUser.mockResolvedValue([photo('a')])
    await renderPage()
    expect(await screen.findByTestId('thumb-a')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a refused upload says why on its own row', async () => {
    upload.mockRejectedValue(new ApiError(403, 'tier_limit', 'tier_limit', { source: 'storage' }))
    await renderPage()
    await pick([file('a.jpg')])
    expect(await screen.findByText(/Photo storage is full/)).toBeInTheDocument()
  })
})

it('an evening photo is saved under its own day, not the next one it already was in UTC', async () => {
  listForUser.mockResolvedValue([{ ...photo('a'), taken_at: '2026-12-02T03:30:00Z' }]) // 7:30 pm on the 1st here
  await renderPage()
  fireEvent.click(await screen.findByTestId('thumb-a'))
  expect(mockLightbox).toHaveBeenLastCalledWith(expect.objectContaining({ day: '2026-12-01' }))
})

describe('signed out (row 108)', () => {
  it('goes to sign-in, coming back to /photos, and never asks for the photos', async () => {
    mockAuth = { user: null, loading: false }
    render(<UserPhotosPage />)
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/login?next=%2Fphotos'))
    expect(listForUser).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: 'Upload photos' })).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('waits while sign-in is still being checked: no redirect, no request', async () => {
    mockAuth = { user: null, loading: true }
    render(<UserPhotosPage />)
    await act(async () => {})
    expect(mockReplace).not.toHaveBeenCalled()
    expect(listForUser).not.toHaveBeenCalled()
  })

  it('signed in, the library loads once and nothing redirects', async () => {
    listForUser.mockResolvedValue([photo('a')])
    render(<UserPhotosPage />)
    expect(await screen.findByTestId('thumb-a')).toBeInTheDocument()
    expect(listForUser).toHaveBeenCalledTimes(1)
    expect(mockReplace).not.toHaveBeenCalled()
  })
})

it('the chooser takes several photos', async () => {
  await renderPage()
  expect(input().multiple).toBe(true)
  expect(input().accept).toBe('image/*')
  expect(screen.getByRole('button', { name: 'Upload photos' })).toBeInTheDocument()
})

it('uploads ten photos three at a time, a row each, and refreshes the library once at the end', async () => {
  const resolvers: Array<() => void> = []
  let pending = 0
  let maxPending = 0
  upload.mockImplementation((f: File) => new Promise<Photo>((res) => {
    pending++; maxPending = Math.max(maxPending, pending)
    resolvers.push(() => { pending--; res(photo(f.name)) })
  }))
  await renderPage()
  const names = Array.from({ length: 10 }, (_, i) => `p${i}.jpg`)
  await pick(names.map((n) => file(n)))
  expect(upload).toHaveBeenCalledTimes(3)
  for (const n of names) expect(screen.getByText(n)).toBeInTheDocument()
  expect(screen.getAllByText('Waiting…')).toHaveLength(7)
  expect(screen.getAllByRole('progressbar')).toHaveLength(3)

  listForUser.mockResolvedValue(names.map((n) => photo(n)))
  for (let i = 0; i < 10; i++) {
    await waitFor(() => expect(resolvers.length).toBeGreaterThan(i))
    await act(async () => { resolvers[i]() })
  }
  await waitFor(() => expect(screen.getAllByText('Added')).toHaveLength(10))
  expect(upload).toHaveBeenCalledTimes(10)
  expect(maxPending).toBe(3)
  // The first load, then one refresh when the queue empties: not one per photo.
  await waitFor(() => expect(listForUser).toHaveBeenCalledTimes(2))
  expect(await screen.findByTestId('thumb-p9.jpg')).toBeInTheDocument()
  // Nothing is attached anywhere: these photos only go into the library.
  expect(attach).not.toHaveBeenCalled()
})

it('a dropped connection holds back only its rows; Try now sends only those and the rest are not repeated', async () => {
  let online = false
  upload.mockImplementation((f: File) =>
    f.name.startsWith('cut') && !online ? Promise.reject(new Error('upload network error')) : Promise.resolve(photo(f.name)))
  await renderPage()
  await pick([file('a.jpg'), file('cut1.jpg'), file('b.jpg'), file('cut2.jpg')])
  expect(await screen.findAllByText('Interrupted. Trying again soon.')).toHaveLength(2)
  expect(screen.getAllByText('Added')).toHaveLength(2)
  expect(upload).toHaveBeenCalledTimes(4)
  // Not refreshed on a connection that has just dropped: once, when they are all in.
  expect(listForUser).toHaveBeenCalledTimes(1)

  online = true
  // Both taps before either finishes, so the library refreshes once more, not twice.
  await act(async () => {
    for (const button of screen.getAllByRole('button', { name: 'Try now' })) fireEvent.click(button)
  })
  await waitFor(() => expect(screen.getAllByText('Added')).toHaveLength(4))
  expect(upload).toHaveBeenCalledTimes(6)
  expect(upload.mock.calls.slice(4).map(([f]) => (f as File).name).sort()).toEqual(['cut1.jpg', 'cut2.jpg'])
  await waitFor(() => expect(listForUser).toHaveBeenCalledTimes(2))
})

it('a photo over 50 MB or of the wrong type fails on its own row; the others finish', async () => {
  upload.mockImplementation((f: File) =>
    f.name === 'doc.pdf' ? Promise.reject(new ApiError(415, 'unsupported_mime', 'unsupported_mime')) : Promise.resolve(photo(f.name)))
  await renderPage()
  await pick([file('ok.jpg'), file('huge.jpg', 52428801), file('doc.pdf')])
  expect(await screen.findByText('This photo is over 50 MB.')).toBeInTheDocument()
  expect(await screen.findByText("This file isn't a photo we can use.")).toBeInTheDocument()
  expect(await screen.findByText('Added')).toBeInTheDocument()
  // The big one is never sent, and it offers no Try again (it would fail the same way).
  expect(upload.mock.calls.map(([f]) => (f as File).name)).not.toContain('huge.jpg')
  expect(screen.getAllByRole('button', { name: 'Try again' })).toHaveLength(1)
})

it('a second pick while the first is uploading shares the same three slots', async () => {
  let pending = 0
  let maxPending = 0
  const resolvers: Array<() => void> = []
  upload.mockImplementation((f: File) => new Promise<Photo>((res) => {
    pending++; maxPending = Math.max(maxPending, pending)
    resolvers.push(() => { pending--; res(photo(f.name)) })
  }))
  await renderPage()
  await pick([file('a.jpg'), file('b.jpg')])
  await pick([file('c.jpg'), file('d.jpg')])
  expect(upload).toHaveBeenCalledTimes(3)
  for (let i = 0; i < 4; i++) {
    await waitFor(() => expect(resolvers.length).toBeGreaterThan(i))
    await act(async () => { resolvers[i]() })
  }
  await waitFor(() => expect(screen.getAllByText('Added')).toHaveLength(4))
  expect(maxPending).toBe(3)
})

describe('Google Photos (row 110)', () => {
  it('"Add from Google Photos" sits right next to "Upload photos"', async () => {
    await renderPage()
    const google = await screen.findByRole('button', { name: 'Add from Google Photos' })
    const upload = screen.getByRole('button', { name: 'Upload photos' })
    // GooglePhotosPick keeps its own wrapper: that wrapper is the next thing after Upload photos.
    expect(upload.nextElementSibling).toContainElement(google)
  })

  it('reloads the library when a Google Photos pick finishes', async () => {
    const listForLibrary = api.photoImports.listForLibrary as jest.Mock
    listForLibrary.mockResolvedValueOnce([
      { id: 'i1', entry_id: null, status: 'copying', added_count: 0, already_there: 0, skipped_videos: 0, failed_names: [], over_limit: 0, over_storage: 0 },
    ])
    listForLibrary.mockResolvedValue([
      { id: 'i1', entry_id: null, status: 'done', added_count: 2, already_there: 0, skipped_videos: 0, failed_names: [], over_limit: 0, over_storage: 0 },
    ])
    listForUser.mockResolvedValueOnce([]).mockResolvedValue([photo('g1'), photo('g2')])
    jest.useFakeTimers()
    try {
      render(<UserPhotosPage />)
      // First load (copying) commits; the next act lets the 3 s poll see it finish.
      await act(async () => { await jest.advanceTimersByTimeAsync(100) })
      await act(async () => { await jest.advanceTimersByTimeAsync(3500) })
      expect(await screen.findByText('2 photos added from Google Photos')).toBeInTheDocument()
      await waitFor(() => expect(screen.getByTestId('thumb-g2')).toBeInTheDocument())
    } finally {
      jest.useRealTimers()
    }
  })
})

describe("coming back from Google's connect screen (row 110 review)", () => {
  it('says which account to use after a wrong-account connect', async () => {
    mockSearch = new URLSearchParams('google=wrong_account&expected=mum@example.com')
    await renderPage()
    expect(await screen.findByText('Use the Google account you connected for Calendar (mum@example.com).')).toBeInTheDocument()
  })

  it('says Google Photos is connected after a good connect', async () => {
    mockSearch = new URLSearchParams('google=connected')
    await renderPage()
    expect(await screen.findByText('Google Photos connected. You can add photos from Google Photos now.')).toBeInTheDocument()
  })
})

describe('deleting a photo', () => {
  it('says it leaves the entries too, that it can’t be undone, and when it is erased', async () => {
    listForUser.mockResolvedValue([photo('p1')])
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(false)
    await renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Delete photo' }))
    const said = confirm.mock.calls[0][0]
    expect(said).toMatch(/every entry it’s on/)
    expect(said).toMatch(/can’t undo this/)
    expect(said).toMatch(/for good after 30 days/)
    expect(api.photos.delete).not.toHaveBeenCalled()
    confirm.mockRestore()
  })
})

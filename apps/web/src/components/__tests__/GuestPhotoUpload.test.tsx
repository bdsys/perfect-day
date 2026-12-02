import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import GuestPhotoUpload from '../GuestPhotoUpload'

function res(status: number, body: unknown = {}, headers: Record<string, string> = {}) {
  return {
    status,
    ok: status < 400,
    json: async () => body,
    blob: async () => new Blob(['x'], { type: 'image/jpeg' }),
    headers: { get: (k: string) => headers[k] ?? null },
  }
}
const err = (status: number, code: string, headers: Record<string, string> = {}) => res(status, { detail: code }, headers)

const files = (n: number) =>
  Array.from({ length: n }, (_, i) => new File([`img${i}`], `p${i}.jpg`, { type: 'image/jpeg' }))

const fetchMock = jest.fn()
type Call = { url: string; init: RequestInit }
const calls = (): Call[] => fetchMock.mock.calls.map(([url, init]) => ({ url, init: init ?? {} }))
const uploads = () => calls().filter((c) => c.url.endsWith('/photos') && c.init.method === 'POST')

let n = 0
beforeEach(() => {
  jest.useRealTimers()
  localStorage.clear()
  window.history.replaceState(null, '', '/p/tok')
  fetchMock.mockReset()
  global.fetch = fetchMock as unknown as typeof fetch
  n = 0
  jest.spyOn(URL, 'createObjectURL').mockImplementation(() => `blob:${++n}`)
  jest.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
})
afterEach(() => jest.restoreAllMocks())

function pick(list: File[]) {
  fireEvent.change(screen.getByLabelText('Choose photos'), { target: { files: list } })
}
function setName(v = 'Dana') {
  fireEvent.change(screen.getByLabelText('Your name for these photos'), { target: { value: v } })
}

describe('GuestPhotoUpload', () => {
  it('asks_for_name_once_then_uploads_each_file_in_order', async () => {
    let release!: () => void
    const gate = new Promise<void>((r) => (release = r))
    let up = 0
    fetchMock.mockImplementation(async (url: string, init: RequestInit = {}) => {
      if (url.endsWith('/photo-senders')) return res(201, { sender_id: 's', secret: 'sec' })
      if (url.endsWith('/photos') && init.method === 'POST') {
        up += 1
        if (up === 2) await gate
        return res(201, { id: `g${up}`, status: 'processing' })
      }
      return res(200, { name: 'Dana', photos: [] })
    })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    setName()
    pick(files(3))
    expect(await screen.findByText('Sending 2 of 3…')).toBeInTheDocument()
    expect(uploads()).toHaveLength(2)
    release()
    await waitFor(() => expect(uploads()).toHaveLength(3))
    const senders = calls().filter((c) => c.url.endsWith('/photo-senders'))
    expect(senders).toHaveLength(1)
    expect(JSON.parse(String(senders[0].init.body))).toEqual({ name: 'Dana' })
    for (const u of uploads()) {
      expect((u.init.headers as Record<string, string>)['Content-Type']).toBe('application/octet-stream')
      expect((u.init.headers as Record<string, string>)['X-Photo-Secret']).toBe('sec')
      expect(u.url).not.toContain('sec')
    }
    expect((uploads()[0].init.body as File).name).toBe('p0.jpg')
    expect((uploads()[2].init.body as File).name).toBe('p2.jpg')
    // A second pick reuses the secret: no new sender.
    await waitFor(() => expect(screen.queryByText(/Sending/)).not.toBeInTheDocument())
    pick(files(1))
    await waitFor(() => expect(uploads()).toHaveLength(4))
    expect(calls().filter((c) => c.url.endsWith('/photo-senders'))).toHaveLength(1)
  })

  it('remembers_secret_and_reads_fragment', async () => {
    window.history.replaceState(null, '', '/p/tok#photos=abc')
    fetchMock.mockResolvedValue(res(200, { name: 'Dana', photos: [] }))
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    await waitFor(() => expect(JSON.parse(localStorage.getItem('pd-photo-senders') ?? '{}')).toEqual({ tok: 'abc' }))
    expect(window.location.hash).toBe('')
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    const list = calls()[0]
    expect(list.url).toMatch(/\/v1\/public\/tok\/photos$/)
    expect((list.init.headers as Record<string, string>)['X-Photo-Secret']).toBe('abc')
    expect(list.url).not.toContain('abc')
  })

  it('reads a stored secret and forgets it when the API does not know it', async () => {
    localStorage.setItem('pd-photo-senders', JSON.stringify({ tok: 'old' }))
    fetchMock.mockResolvedValue(err(404, 'sender_not_found'))
    render(<GuestPhotoUpload token="tok" sharedBy={null} open />)
    await waitFor(() => expect(JSON.parse(localStorage.getItem('pd-photo-senders') ?? '{}')).toEqual({}))
    expect(await screen.findByLabelText('Your name for these photos')).toBeInTheDocument()
  })

  it('shows_private_link_with_copy_after_first_upload', async () => {
    fetchMock.mockImplementation(async (url: string, init: RequestInit = {}) => {
      if (url.endsWith('/photo-senders')) return res(201, { sender_id: 's', secret: 'sec9' })
      if (init.method === 'POST') return res(201, { id: 'g1', status: 'processing' })
      return res(200, { name: 'Dana', photos: [{ id: 'g1', status: 'processing', created_at: 'x' }] })
    })
    const writeText = jest.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    setName()
    pick(files(1))
    expect(await screen.findByText(/#photos=sec9/)).toBeInTheDocument()
    expect(screen.getByText('Keep this link to see or delete the photos you sent:')).toBeInTheDocument()
    expect(screen.getByText("Don't share it: it opens the photos you sent.")).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(expect.stringContaining('/p/tok#photos=sec9')))
    expect(JSON.parse(localStorage.getItem('pd-photo-senders') ?? '{}')).toEqual({ tok: 'sec9' })
  })

  it('status_labels', async () => {
    localStorage.setItem('pd-photo-senders', JSON.stringify({ tok: 'sec' }))
    fetchMock.mockImplementation(async (url: string, init: RequestInit = {}) => {
      if (url.includes('/thumb')) return res(200)
      if (init.method === 'DELETE') return res(204)
      return res(200, {
        name: 'Dana',
        photos: [
          { id: 'a', status: 'processing', created_at: 'x' },
          { id: 'b', status: 'failed', created_at: 'x' },
          { id: 'c', status: 'added', created_at: 'x' },
          { id: 'd', status: 'ready', created_at: 'x' },
        ],
      })
    })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    expect(await screen.findByText('Getting ready…')).toBeInTheDocument()
    expect(screen.getByText("We couldn't use this one.")).toBeInTheDocument()
    expect(screen.getByText('Kept')).toBeInTheDocument()
    const items = screen.getAllByRole('listitem')
    expect(items).toHaveLength(4)
    expect(screen.getAllByRole('button', { name: 'Delete' })).toHaveLength(2) // ready and failed; never processing or kept
  })

  it('ready photos can be deleted and the thumbnails use the header', async () => {
    localStorage.setItem('pd-photo-senders', JSON.stringify({ tok: 'sec' }))
    let listed = 0
    fetchMock.mockImplementation(async (url: string, init: RequestInit = {}) => {
      if (url.includes('/thumb')) return res(200)
      if (init.method === 'DELETE') return res(204)
      listed += 1
      return res(200, {
        name: 'Dana',
        photos: listed === 1 ? [{ id: 'd', status: 'ready', created_at: 'x' }] : [],
      })
    })
    const { unmount } = render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    await waitFor(() => expect(screen.getByRole('img')).toHaveAttribute('src', 'blob:1'))
    const thumb = calls().find((c) => c.url.includes('/thumb'))!
    expect(thumb.url).toMatch(/\/photos\/d\/thumb$/)
    expect((thumb.init.headers as Record<string, string>)['X-Photo-Secret']).toBe('sec')
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(screen.queryByRole('img')).not.toBeInTheDocument())
    expect(calls().some((c) => c.init.method === 'DELETE' && c.url.endsWith('/photos/d'))).toBe(true)
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:1')
    unmount()
  })

  it('revokes thumbnail URLs on unmount', async () => {
    localStorage.setItem('pd-photo-senders', JSON.stringify({ tok: 'sec' }))
    fetchMock.mockImplementation(async (url: string) =>
      url.includes('/thumb') ? res(200) : res(200, { name: 'D', photos: [{ id: 'd', status: 'ready', created_at: 'x' }] }),
    )
    const { unmount } = render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    await waitFor(() => expect(screen.getByRole('img')).toBeInTheDocument())
    unmount()
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:1')
  })

  it('a kept photo that the API refuses to delete is shown as Kept', async () => {
    localStorage.setItem('pd-photo-senders', JSON.stringify({ tok: 'sec' }))
    let listed = 0
    fetchMock.mockImplementation(async (url: string, init: RequestInit = {}) => {
      if (url.includes('/thumb')) return res(200)
      if (init.method === 'DELETE') return err(409, 'photo_kept')
      listed += 1
      return res(200, { name: 'D', photos: [{ id: 'd', status: listed === 1 ? 'ready' : 'added', created_at: 'x' }] })
    })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    expect(await screen.findByText('Kept')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument()
  })

  const cases: [string, number, string, string][] = [
    ['diary_full', 409, 'diary_full', "This diary isn't taking more photos right now."],
    ['sender_full', 409, 'sender_full', "You've sent 20 photos, the most one person can send here."],
    ['link_full', 409, 'link_full', 'This page has all the photos it can take.'],
    ['unsupported_mime', 415, 'unsupported_mime', "That file isn't a photo we can use."],
    ['413', 413, 'size_exceeds_limit', 'That photo is over 50 MB.'],
    ['photos_closed', 409, 'photos_closed', "Photos can't be added here any more."],
  ]
  it.each(cases)('maps_errors_to_copy: %s', async (_n, status, code, copy) => {
    fetchMock.mockImplementation(async (url: string, init: RequestInit = {}) => {
      if (url.endsWith('/photo-senders')) return res(201, { sender_id: 's', secret: 'sec' })
      if (init.method === 'POST') return err(status, code)
      return res(200, { name: 'Dana', photos: [] })
    })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    setName()
    pick(files(1))
    expect(await screen.findByText(copy)).toBeInTheDocument()
  })

  it('maps a 429 to the wait message', async () => {
    fetchMock.mockImplementation(async (url: string) => (url.endsWith('/photo-senders') ? err(429, 'rate_limited') : res(200)))
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    setName()
    pick(files(1))
    expect(await screen.findByText('Too many tries. Please wait a little and try again.')).toBeInTheDocument()
  })

  it('asks for a name before sending', async () => {
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    pick(files(1))
    expect(await screen.findByText('Please type your name (up to 60 letters).')).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('retries_busy_503_after_5s_up_to_5_times', async () => {
    jest.useFakeTimers()
    let up = 0
    fetchMock.mockImplementation(async (url: string, init: RequestInit = {}) => {
      if (url.endsWith('/photo-senders')) return res(201, { sender_id: 's', secret: 'sec' })
      if (init.method === 'POST') {
        up += 1
        return err(503, 'busy', { 'Retry-After': '5' })
      }
      return res(200, { name: 'Dana', photos: [] })
    })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    setName()
    pick(files(1))
    await act(async () => {
      await jest.advanceTimersByTimeAsync(0)
    })
    expect(up).toBe(1)
    await act(async () => {
      await jest.advanceTimersByTimeAsync(4900)
    })
    expect(up).toBe(1)
    await act(async () => {
      await jest.advanceTimersByTimeAsync(200)
    })
    expect(up).toBe(2)
    await act(async () => {
      await jest.advanceTimersByTimeAsync(5000 * 4)
    })
    expect(up).toBe(6) // the first try plus 5 retries
    await act(async () => {
      await jest.advanceTimersByTimeAsync(30000)
    })
    expect(up).toBe(6)
    expect(screen.getByText('Too many photos are arriving right now. Please try again in a minute.')).toBeInTheDocument()
  })

  it('a 429 on an upload stops the rest of the pick', async () => {
    fetchMock.mockImplementation(async (url: string, init: RequestInit = {}) => {
      if (url.endsWith('/photo-senders')) return res(201, { sender_id: 's', secret: 'sec' })
      if (init.method === 'POST') return err(429, 'rate_limited')
      return res(200, { name: 'Dana', photos: [] })
    })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    setName()
    pick(files(3))
    expect(await screen.findByText(/Too many tries\. Please wait a little and try again\./)).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText(/Sending/)).not.toBeInTheDocument())
    expect(uploads()).toHaveLength(1) // not three doomed requests
    expect(screen.getAllByRole('alert')).toHaveLength(1)
  })

  it('onlyOwn: nothing without a secret', () => {
    const { container } = render(<GuestPhotoUpload token="tok" sharedBy="Sam" open={false} onlyOwn />)
    expect(container).toBeEmptyDOMElement()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('closed_party_shows_before_start_note', () => {
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open={false} closedNote="You can add photos here once the party starts." />)
    expect(screen.getByText('You can add photos here once the party starts.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Choose photos')).not.toBeInTheDocument()
  })

  it('privacy_line_uses_name_without_pronoun', () => {
    const { unmount } = render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    expect(screen.getByRole('heading', { name: 'Add your photos' })).toBeInTheDocument()
    expect(
      screen.getByText(
        'Only Sam and the people helping keep this diary will see your photos. They may be added to a private family diary.',
      ),
    ).toBeInTheDocument()
    unmount()
    render(<GuestPhotoUpload token="tok" sharedBy={null} open />)
    expect(
      screen.getByText('Only the family who asked will see your photos. They may be added to a private family diary.'),
    ).toBeInTheDocument()
  })
})

describe('GuestPhotoUpload polling', () => {
  const lists = () => calls().filter((c) => c.url.endsWith('/photos') && !c.init.method)
  const thumbs = () => calls().filter((c) => c.url.includes('/thumb'))
  // A fresh body each time, as JSON parsing gives.
  const processing = () => ({ name: 'Dana', photos: [{ id: 'a', status: 'processing', created_at: 'x' }] })
  const ready = () => ({ name: 'Dana', photos: [{ id: 'a', status: 'ready', created_at: 'x' }] })
  // In 1 s steps: React applies the state updates that schedule the next poll as each act() ends.
  async function advance(ms: number) {
    let left = ms
    do {
      const step = Math.min(left, 1000)
      await act(async () => {
        await jest.advanceTimersByTimeAsync(step)
      })
      left -= step
    } while (left > 0)
  }

  beforeEach(() => {
    jest.useFakeTimers()
    localStorage.setItem('pd-photo-senders', JSON.stringify({ tok: 'sec' }))
  })

  it('a failed poll is followed by another', async () => {
    let listed = 0
    fetchMock.mockImplementation(async () => {
      listed += 1
      return listed === 2 ? err(500, 'boom') : res(200, processing())
    })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    await advance(0)
    expect(lists()).toHaveLength(1)
    await advance(3000)
    expect(lists()).toHaveLength(2) // this one fails
    await advance(5999)
    expect(lists()).toHaveLength(2) // waits longer after a failure
    await advance(1)
    expect(lists()).toHaveLength(3)
    expect(screen.getByText('Getting ready…')).toBeInTheDocument()
    await advance(3000) // back to every 3 s once a poll succeeds
    expect(lists()).toHaveLength(4)
  })

  it('backs off on 429: 3, 6, 12, then every 12 s', async () => {
    let listed = 0
    fetchMock.mockImplementation(async () => {
      listed += 1
      return listed === 1 ? res(200, processing()) : err(429, 'rate_limited')
    })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    await advance(0)
    expect(lists()).toHaveLength(1)
    await advance(3000) // t=3
    expect(lists()).toHaveLength(2)
    await advance(5999)
    expect(lists()).toHaveLength(2)
    await advance(1) // t=9
    expect(lists()).toHaveLength(3)
    await advance(11999)
    expect(lists()).toHaveLength(3)
    await advance(1) // t=21
    expect(lists()).toHaveLength(4)
    await advance(12000) // t=33: capped at 12 s
    expect(lists()).toHaveLength(5)
  })

  it('stops polling once nothing is processing', async () => {
    let listed = 0
    fetchMock.mockImplementation(async (url: string) => {
      if (url.includes('/thumb')) return res(200)
      listed += 1
      return res(200, listed === 1 ? processing() : ready())
    })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    await advance(0)
    await advance(3000)
    expect(lists()).toHaveLength(2)
    await advance(60000)
    expect(lists()).toHaveLength(2)
    expect(screen.queryByText('Getting ready…')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Check again' })).not.toBeInTheDocument()
  })

  it('stops after about two minutes and offers Check again', async () => {
    fetchMock.mockImplementation(async () => res(200, processing()))
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    await advance(0)
    expect(screen.queryByRole('button', { name: 'Check again' })).not.toBeInTheDocument()
    await advance(125000)
    const polled = lists().length
    expect(polled).toBeGreaterThanOrEqual(30)
    expect(polled).toBeLessThanOrEqual(42)
    await advance(60000)
    expect(lists()).toHaveLength(polled) // stopped
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
    await advance(0)
    expect(lists()).toHaveLength(polled + 1)
    expect(screen.queryByRole('button', { name: 'Check again' })).not.toBeInTheDocument()
    await advance(3000) // polling again
    expect(lists()).toHaveLength(polled + 2)
  })

  it('a thumbnail that fails to load is fetched again', async () => {
    let asked = 0
    fetchMock.mockImplementation(async (url: string) => {
      if (url.includes('/thumb')) {
        asked += 1
        return asked === 1 ? err(500, 'boom') : res(200)
      }
      return res(200, ready())
    })
    render(<GuestPhotoUpload token="tok" sharedBy="Sam" open />)
    await advance(0)
    expect(thumbs()).toHaveLength(1)
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    await advance(3000)
    expect(thumbs()).toHaveLength(2)
    expect(screen.getByRole('img')).toHaveAttribute('src', 'blob:1')
  })
})

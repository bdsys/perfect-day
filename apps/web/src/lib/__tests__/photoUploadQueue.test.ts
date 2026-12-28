import { api, ApiError, setAccessToken, type Photo } from '../api'
import {
  BUSY_WAIT_MS, MAX_AUTO_TRIES, RETRY_PAUSES_MS, RETURN_PAUSE_MS, SCREEN_IDLE_MS, UPLOAD_INTERRUPTED,
  createPhotoUploadQueue,
} from '../photoUploadQueue'

jest.mock('../api', () => {
  const actual = jest.requireActual('../api')
  return { ...actual, api: { photos: { upload: jest.fn(), findUpload: jest.fn() } } }
})
const mockWantScreen = jest.fn()
const mockScreenBack = jest.fn()
jest.mock('../screenLock', () => ({
  createScreenLock: () => ({ want: (on: boolean) => mockWantScreen(on), onVisible: () => mockScreenBack() }),
}))

const upload = api.photos.upload as jest.Mock
const findUpload = api.photos.findUpload as jest.Mock
const photo = (id: string) => ({ id }) as Photo
const file = (n = 'a.jpg') => new File(['x'], n, { type: 'image/jpeg' })
const dropped = () => new Error('upload network error')
const token = (sub: string) => `h.${btoa(JSON.stringify({ sub, iat: 1, exp: 901 }))}.s`

let online = true
let visible = true
const goes = {
  offline() { online = false; window.dispatchEvent(new Event('offline')) },
  online() { online = true; window.dispatchEvent(new Event('online')) },
  hidden() { visible = false; document.dispatchEvent(new Event('visibilitychange')) },
  visible() { visible = true; document.dispatchEvent(new Event('visibilitychange')) },
}
const wait = (ms: number) => jest.advanceTimersByTimeAsync(ms)
const settle = () => wait(0)

function leaving(): boolean {
  const e = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(e)
  return e.defaultPrevented
}

type Queue = ReturnType<typeof createPhotoUploadQueue>
const made: Array<() => void> = []
function make(options: Partial<Parameters<Queue['setOptions']>[0]> = {}) {
  const queue = createPhotoUploadQueue()
  const onSettled = jest.fn()
  queue.setOptions({ onSettled, ...options })
  made.push(queue.mount())
  const row = (i = 0) => queue.getItems()[i]
  return { queue, onSettled, row }
}

beforeEach(() => {
  jest.useFakeTimers()
  jest.resetAllMocks()
  findUpload.mockResolvedValue(null)
  online = true
  visible = true
  Object.defineProperty(navigator, 'onLine', { get: () => online, configurable: true })
  Object.defineProperty(document, 'visibilityState', { get: () => (visible ? 'visible' : 'hidden'), configurable: true })
  setAccessToken(token('u1'))
})
afterEach(async () => {
  // Let what a test left waiting finish: an unfinished queue goes on listening for the
  // network, on purpose, and would answer the next test's events.
  upload.mockResolvedValue(photo('end'))
  findUpload.mockResolvedValue(null)
  goes.online(); goes.visible()
  await wait(60 * 60_000)
  made.splice(0).forEach((unmount) => unmount())
  jest.useRealTimers()
})

describe('an interrupted photo goes again by itself', () => {
  it('after a pause, with the same id both times', async () => {
    upload.mockRejectedValueOnce(dropped()).mockResolvedValue(photo('p1'))
    const { queue, row, onSettled } = make()
    queue.addFiles([file()])
    await settle()
    expect(row()).toMatchObject({ status: 'waiting', waitingFor: 'pause' })
    expect(row().error).toBeUndefined()
    await wait(RETRY_PAUSES_MS[0] - 1)
    expect(upload).toHaveBeenCalledTimes(1)
    await wait(1)
    expect(upload).toHaveBeenCalledTimes(2)
    expect(row().status).toBe('done')
    const ids = upload.mock.calls.map((c) => c[2].uploadId)
    expect(ids[0]).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
    expect(ids[1]).toBe(ids[0])
    expect(onSettled).toHaveBeenCalledTimes(1)
  })

  it('a limited number of times, then says so and offers Try again, which starts afresh', async () => {
    upload.mockRejectedValue(dropped())
    const { queue, row } = make()
    queue.addFiles([file()])
    await wait(10 * 60_000)
    expect(upload).toHaveBeenCalledTimes(1 + MAX_AUTO_TRIES)
    expect(row()).toMatchObject({ status: 'error', error: UPLOAD_INTERRUPTED })
    goes.hidden(); goes.visible(); goes.offline(); goes.online()
    await wait(10 * 60_000)
    expect(upload).toHaveBeenCalledTimes(1 + MAX_AUTO_TRIES)

    queue.retry(row().id)
    await wait(10 * 60_000)
    expect(upload).toHaveBeenCalledTimes(2 * (1 + MAX_AUTO_TRIES))
    expect(new Set(upload.mock.calls.map((c) => c[2].uploadId)).size).toBe(1)
  })

  it('asks first whether the photo got there: if only the answer was lost, it is not sent again', async () => {
    upload.mockRejectedValue(dropped())
    findUpload.mockResolvedValue(photo('stored'))
    const afterUpload = jest.fn(async () => false)
    const { queue, row } = make({ afterUpload })
    queue.addFiles([file()])
    await settle()
    expect(findUpload).not.toHaveBeenCalled()
    await wait(RETRY_PAUSES_MS[0])
    expect(row().status).toBe('done')
    expect(upload).toHaveBeenCalledTimes(1)
    expect(findUpload).toHaveBeenCalledWith({ uploadId: upload.mock.calls[0][2].uploadId, owner: 'u1' })
    expect(afterUpload).toHaveBeenCalledWith('stored')
  })

  it('does not send a whole photo while even the small question fails', async () => {
    upload.mockRejectedValue(dropped())
    findUpload.mockRejectedValue(dropped())
    const { queue, row } = make()
    queue.addFiles([file()])
    await wait(10 * 60_000)
    expect(row()).toMatchObject({ status: 'error', error: UPLOAD_INTERRUPTED })
    expect(upload).toHaveBeenCalledTimes(1)
    expect(findUpload).toHaveBeenCalledTimes(MAX_AUTO_TRIES)
  })

  it('every try says which entry the photo is for: the one it was picked on', async () => {
    upload.mockRejectedValueOnce(dropped()).mockResolvedValue(photo('p'))
    const { queue, onSettled } = make({ entryId: 'e1' })
    queue.addFiles([file()])
    queue.setOptions({ onSettled, entryId: 'e2' })
    await wait(RETRY_PAUSES_MS[0])
    expect(upload.mock.calls.map((c) => c[2].entryId)).toEqual(['e1', 'e1'])
  })

  it('two different photos have different ids', async () => {
    upload.mockResolvedValue(photo('p'))
    const { queue } = make()
    queue.addFiles([file('a'), file('b')])
    await settle()
    expect(upload.mock.calls[0][2].uploadId).not.toBe(upload.mock.calls[1][2].uploadId)
  })

  it.each([502, 503, 504, 522, 408])('a server that is restarting or out of reach (%i) counts as interrupted', async (status) => {
    upload.mockRejectedValueOnce(new ApiError(status, `HTTP ${status}`)).mockResolvedValue(photo('p1'))
    const { queue, row } = make()
    queue.addFiles([file()])
    await wait(RETRY_PAUSES_MS[0])
    expect(row().status).toBe('done')
  })

  it('attaching that was cut off is repeated without sending the photo again', async () => {
    upload.mockResolvedValue(photo('p1'))
    const afterUpload = jest.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValue(undefined)
    const { queue, row } = make({ afterUpload })
    queue.addFiles([file()])
    await settle()
    expect(row().status).toBe('waiting')
    await wait(RETRY_PAUSES_MS[0])
    expect(row().status).toBe('done')
    expect(upload).toHaveBeenCalledTimes(1)
    expect(afterUpload.mock.calls).toEqual([['p1'], ['p1']])
  })
})

describe('a photo the person had already', () => {
  const had = (id: string) => ({ ...photo(id), already_in_library: true })

  it('is done, and says it is in the library', async () => {
    upload.mockResolvedValueOnce(had('p1')).mockResolvedValueOnce(photo('p2'))
    const { queue, row } = make()
    queue.addFiles([file(), file('new.jpg')])
    await settle()
    expect(row(0)).toMatchObject({ status: 'done', already: 'library' })
    expect(row(1).status).toBe('done')
    expect(row(1).already).toBeUndefined()
  })

  it.each([[false, 'added'], [true, 'entry']])('for an entry where it was there already: %s', async (there, already) => {
    upload.mockResolvedValue(had('p1'))
    const { queue, row } = make({ entryId: 'e1', afterUpload: jest.fn().mockResolvedValue(there) })
    queue.addFiles([file()])
    await settle()
    expect(row()).toMatchObject({ status: 'done', already })
  })

  it('a new photo is just added, also when the entry has it from a try whose answer was lost', async () => {
    upload.mockResolvedValue(photo('p1'))
    const { queue, row } = make({ afterUpload: jest.fn().mockRejectedValueOnce(dropped()).mockResolvedValue(true) })
    queue.addFiles([file()])
    await wait(RETRY_PAUSES_MS[0])
    expect(row().status).toBe('done')
    expect(row().already).toBeUndefined()
  })

  it('does not claim it was on the entry when an earlier try may have put it there', async () => {
    upload.mockResolvedValue(had('p1'))
    const { queue, row } = make({ afterUpload: jest.fn().mockRejectedValueOnce(dropped()).mockResolvedValue(true) })
    queue.addFiles([file()])
    await wait(RETRY_PAUSES_MS[0])
    expect(upload).toHaveBeenCalledTimes(1)
    expect(row()).toMatchObject({ status: 'done', already: 'added' })
  })
})

describe('no network, or the page is not on screen', () => {
  it('waits for the network instead of using up its tries, then carries on', async () => {
    upload.mockImplementation(async () => { if (!online) throw dropped(); return photo('p') })
    const { queue, row, onSettled } = make()
    goes.offline()
    queue.addFiles([file('a'), file('b'), file('c'), file('d')])
    await wait(60 * 60_000)
    expect(upload).toHaveBeenCalledTimes(4)
    expect(row()).toMatchObject({ status: 'waiting', waitingFor: 'network' })
    expect(onSettled).not.toHaveBeenCalled()
    goes.online()
    await wait(RETURN_PAUSE_MS)
    expect(queue.getItems().map((i) => i.status)).toEqual(['done', 'done', 'done', 'done'])
    expect(onSettled).toHaveBeenCalledTimes(1)
  })

  it('a locked phone: goes again shortly after the person is back', async () => {
    let cut!: (e: Error) => void
    upload.mockImplementationOnce(() => new Promise((_, no) => { cut = no })).mockResolvedValue(photo('p1'))
    const { queue, row } = make()
    queue.addFiles([file()])
    goes.hidden()
    cut(dropped())
    await wait(60 * 60_000)
    expect(upload).toHaveBeenCalledTimes(1)
    goes.visible()
    await wait(RETURN_PAUSE_MS)
    expect(row().status).toBe('done')
    expect(upload).toHaveBeenCalledTimes(2)
  })

  it('back during a long pause: does not make the person wait it out', async () => {
    upload.mockRejectedValue(dropped())
    const { queue } = make()
    queue.addFiles([file()])
    await wait(RETRY_PAUSES_MS[0] + RETRY_PAUSES_MS[1])
    expect(upload).toHaveBeenCalledTimes(3)
    goes.hidden(); goes.visible()
    await wait(RETURN_PAUSE_MS)
    expect(upload).toHaveBeenCalledTimes(4)
  })

  it('a network that keeps coming and going still stops at the limit', async () => {
    upload.mockRejectedValue(dropped())
    const { queue, row } = make()
    queue.addFiles([file()])
    for (let i = 0; i < 20; i++) { goes.offline(); await settle(); goes.online(); await wait(RETURN_PAUSE_MS) }
    expect(upload).toHaveBeenCalledTimes(1 + MAX_AUTO_TRIES)
    expect(row().status).toBe('error')
  })

  it('"Try now" works even when the browser is wrong about being offline', async () => {
    upload.mockRejectedValueOnce(dropped()).mockResolvedValue(photo('p1'))
    const { queue, row } = make()
    goes.offline()
    queue.addFiles([file()])
    await settle()
    queue.retry(row().id)
    await settle()
    expect(row().status).toBe('done')
  })
})

describe('refusals never go again by themselves', () => {
  it.each([
    [new ApiError(413, 'size_exceeds_limit', 'size_exceeds_limit'), 'This photo is over 50 MB.'],
    [new ApiError(415, 'unsupported_mime', 'unsupported_mime'), "This file isn't a photo we can use."],
    [new ApiError(403, 'tier_limit', 'tier_limit', { source: 'photo' }), 'Free plan: 1 photo per entry.'],
    [new ApiError(401, 'unauthorized', 'unauthorized'), "You've been signed out. Sign in again and try."],
    [new Error('unauthorized'), "You've been signed out. Sign in again and try."],
    [new ApiError(500, 'HTTP 500'), "Couldn't add this photo."],
  ])('%s', async (err, text) => {
    upload.mockRejectedValue(err)
    const { queue, row } = make()
    queue.addFiles([file()])
    await wait(60 * 60_000)
    goes.hidden(); goes.visible()
    await wait(60 * 60_000)
    expect(upload).toHaveBeenCalledTimes(1)
    expect(row()).toMatchObject({ status: 'error', error: text })
    expect(leaving()).toBe(false)
  })
})

describe('too many photos at once (429)', () => {
  const busy = (seconds?: number) => Object.assign(new ApiError(429, 'too_many'), { retryAfter: seconds })

  it('waits as long as the server asks, sends nothing meanwhile, then does them all', async () => {
    let blocked = true
    upload.mockImplementation(async () => { if (blocked) throw busy(600); return photo('p') })
    const { queue, row } = make()
    queue.addFiles(Array.from({ length: 8 }, (_, i) => file(`${i}`)))
    await wait(599_000)
    expect(upload).toHaveBeenCalledTimes(3)
    expect(row()).toMatchObject({ status: 'waiting', waitingFor: 'busy' })
    goes.hidden(); goes.visible()
    await wait(500)
    expect(upload).toHaveBeenCalledTimes(3)
    blocked = false
    await wait(60_000)
    expect(queue.getItems().every((i) => i.status === 'done')).toBe(true)
    expect(upload).toHaveBeenCalledTimes(3 + 8)
  })

  it('shows what is in already during a long wait', async () => {
    upload.mockResolvedValueOnce(photo('p1')).mockRejectedValueOnce(busy(3600)).mockResolvedValue(photo('p'))
    const { queue, onSettled } = make()
    queue.addFiles([file('a'), file('b')])
    await settle()
    expect(onSettled).toHaveBeenCalledTimes(1)
    await wait(3600_000)
    expect(onSettled).toHaveBeenCalledTimes(2)
  })

  it('waits a while when the server does not say how long', async () => {
    upload.mockRejectedValueOnce(busy()).mockResolvedValue(photo('p'))
    const { queue, row } = make()
    queue.addFiles([file()])
    await wait(BUSY_WAIT_MS - 1)
    expect(upload).toHaveBeenCalledTimes(1)
    await wait(1)
    expect(row().status).toBe('done')
  })

  it('a limit the browser reports as a dropped connection waits as long as the server asks too', async () => {
    // The server refuses before reading the photo, so a browser still sending may see the
    // connection close instead of the 429. The small question before a resend can read it.
    let limited = true
    upload.mockImplementation(async () => { if (limited) throw dropped(); return photo('p') })
    findUpload.mockImplementation(async () => { if (limited) throw busy(600); return null })
    const { queue, row, onSettled } = make()
    queue.addFiles(Array.from({ length: 6 }, (_, i) => file(`${i}`)))
    await wait(500_000)
    expect(row()).toMatchObject({ status: 'waiting', waitingFor: 'busy' })
    expect(upload.mock.calls.length).toBeLessThanOrEqual(6)
    limited = false
    await wait(200_000)
    expect(queue.getItems().every((i) => i.status === 'done')).toBe(true)
    expect(onSettled).toHaveBeenCalledTimes(1)
  })

  it('does not use up the tries for a dropped connection, and still ends one day', async () => {
    upload.mockRejectedValue(busy(1))
    const { queue, row } = make()
    queue.addFiles([file()])
    await wait(6 * 1000)
    expect(row().status).toBe('waiting')
    await wait(60 * 60_000)
    expect(row().status).toBe('error')
  })
})

describe('leaving the page', () => {
  it('asks first while photos are unfinished, and not once they are in', async () => {
    let finish!: (p: Photo) => void
    upload.mockImplementation(() => new Promise((ok) => { finish = ok }))
    const { queue } = make()
    expect(leaving()).toBe(false)
    queue.addFiles([file()])
    expect(leaving()).toBe(true)
    finish(photo('p1'))
    await settle()
    expect(leaving()).toBe(false)
  })

  it('asks while a photo waits for the network, and after it gave up', async () => {
    upload.mockRejectedValue(dropped())
    const { queue, row } = make()
    goes.offline()
    queue.addFiles([file()])
    await settle()
    expect(leaving()).toBe(true)
    goes.online()
    await wait(10 * 60_000)
    expect(row().status).toBe('error')
    expect(leaving()).toBe(true)
  })

  it('moving to another screen inside the app does not stop the photos', async () => {
    upload.mockRejectedValueOnce(dropped()).mockResolvedValue(photo('p1'))
    const queue = createPhotoUploadQueue()
    queue.setOptions({ onSettled: jest.fn() })
    const unmount = queue.mount()
    queue.addFiles([file()])
    unmount()
    expect(leaving()).toBe(true)
    await wait(RETRY_PAUSES_MS[0])
    expect(queue.getItems()[0].status).toBe('done')
    expect(leaving()).toBe(false)
  })

  it('a photo that gave up on a screen nobody can see any more does not nag', async () => {
    upload.mockRejectedValue(dropped())
    const queue = createPhotoUploadQueue()
    queue.setOptions({ onSettled: jest.fn() })
    const unmount = queue.mount()
    queue.addFiles([file()])
    unmount()
    await wait(10 * 60_000)
    expect(leaving()).toBe(false)
  })
})

describe('the screen stays on', () => {
  const last = () => mockWantScreen.mock.calls.at(-1)?.[0]

  it('while photos upload, and not after', async () => {
    let finish!: (p: Photo) => void
    upload.mockImplementation(() => new Promise((ok) => { finish = ok }))
    const { queue } = make()
    queue.addFiles([file()])
    expect(last()).toBe(true)
    goes.hidden(); goes.visible()
    expect(mockScreenBack).toHaveBeenCalled()
    finish(photo('p1'))
    await settle()
    expect(last()).toBe(false)
  })

  it('not while waiting for a network that may take hours, or for a busy server', async () => {
    upload.mockRejectedValue(dropped())
    const { queue } = make()
    goes.offline()
    queue.addFiles([file()])
    await settle()
    expect(last()).toBe(false)
  })

  it('not when nothing has moved for a long time', async () => {
    let progress!: (p: number) => void
    upload.mockImplementation((_f, onProgress) => { progress = onProgress; return new Promise(() => {}) })
    const { queue } = make()
    queue.addFiles([file()])
    await wait(SCREEN_IDLE_MS - 1000)
    progress(0.5)
    await wait(2000)
    expect(last()).toBe(true)
    await wait(SCREEN_IDLE_MS)
    expect(last()).toBe(false)
  })
})

it('photos picked by one account carry its id, and go to the entry they were picked for', async () => {
  upload.mockRejectedValueOnce(dropped()).mockResolvedValue(photo('p1'))
  const first = jest.fn(async () => false)
  const second = jest.fn(async () => false)
  const { queue } = make({ afterUpload: first })
  queue.addFiles([file()])
  await settle()
  queue.setOptions({ onSettled: jest.fn(), afterUpload: second })
  setAccessToken(token('u2'))
  await wait(RETRY_PAUSES_MS[0])
  expect(upload.mock.calls.map((c) => c[2].owner)).toEqual(['u1', 'u1'])
  expect(first).toHaveBeenCalledWith('p1')
  expect(second).not.toHaveBeenCalled()
})

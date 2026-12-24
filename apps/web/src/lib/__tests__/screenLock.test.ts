import { createScreenLock } from '../screenLock'

type Sentinel = { released: boolean; release: jest.Mock; addEventListener: jest.Mock }
const sentinel = (): Sentinel => {
  const s: Sentinel = {
    released: false,
    release: jest.fn(async () => { s.released = true }),
    addEventListener: jest.fn(),
  }
  return s
}
const settle = async () => { for (let i = 0; i < 5; i++) await Promise.resolve() }
let request: jest.Mock
let held: Sentinel[]

function setVisibility(v: 'visible' | 'hidden') {
  Object.defineProperty(document, 'visibilityState', { value: v, configurable: true })
}

beforeEach(() => {
  setVisibility('visible')
  held = []
  request = jest.fn(async () => { const s = sentinel(); held.push(s); return s })
  Object.defineProperty(navigator, 'wakeLock', { value: { request }, configurable: true })
})
afterEach(() => { delete (navigator as unknown as { wakeLock?: unknown }).wakeLock })

it('asks once while wanted and lets go when done', async () => {
  const lock = createScreenLock()
  lock.want(true); lock.want(true)
  await settle()
  lock.want(true)
  expect(request).toHaveBeenCalledTimes(1)
  expect(request).toHaveBeenCalledWith('screen')
  lock.want(false)
  await settle()
  expect(held[0].release).toHaveBeenCalledTimes(1)
})

it('takes it again on return, because the browser drops it when the page is hidden', async () => {
  const lock = createScreenLock()
  lock.want(true)
  await settle()
  held[0].released = true
  lock.onVisible()
  await settle()
  expect(request).toHaveBeenCalledTimes(2)
  lock.want(false)
  lock.onVisible()
  await settle()
  expect(request).toHaveBeenCalledTimes(2)
})

it('done before the browser answered: lets go as soon as it arrives', async () => {
  const lock = createScreenLock()
  lock.want(true)
  lock.want(false)
  await settle()
  expect(held[0].release).toHaveBeenCalledTimes(1)
})

it('is silent where unsupported, and where refused (low battery)', async () => {
  request.mockRejectedValue(new DOMException('no', 'NotAllowedError'))
  const refused = createScreenLock()
  refused.want(true)
  await settle()
  refused.want(false)
  delete (navigator as unknown as { wakeLock?: unknown }).wakeLock
  const none = createScreenLock()
  expect(() => { none.want(true); none.onVisible(); none.want(false) }).not.toThrow()
})

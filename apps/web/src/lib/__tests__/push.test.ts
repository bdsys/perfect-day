import { api } from '@/lib/api'
import { deviceWord, forgetHere, pushStatus, pushSupport, syncPush, turnOff, turnOn } from '../push'

jest.mock('@/lib/api', () => ({
  api: { push: { state: jest.fn(), turnOn: jest.fn(), check: jest.fn(), turnOff: jest.fn() } },
}))
const server = api.push as unknown as Record<'state' | 'turnOn' | 'check' | 'turnOff', jest.Mock>

const KEY = 'AQID' // 1, 2, 3
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 Version/26.0 Mobile/15E148 Safari/604.1'
const MAC = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15'
const PIXEL = 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/143.0.0.0 Mobile Safari/537.36'
const EDGE = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0'

let sub: ReturnType<typeof subscription> | null
let requestPermission: jest.Mock
let pushManager: { getSubscription: jest.Mock; subscribe: jest.Mock }

function subscription(endpoint = 'https://fcm.googleapis.com/fcm/send/a', key = [1, 2, 3]) {
  return {
    endpoint,
    options: { applicationServerKey: new Uint8Array(key).buffer },
    toJSON: () => ({ endpoint, keys: { p256dh: 'p', auth: 'a' } }),
    unsubscribe: jest.fn(async () => {
      sub = null
      return true
    }),
  }
}

function browser({ ua = PIXEL, push = true, permission = 'default', touch = 5, installed = false } = {}) {
  const set = (on: object, name: string, value: unknown) =>
    Object.defineProperty(on, name, { value, configurable: true, writable: true })
  set(navigator, 'userAgent', ua)
  set(navigator, 'maxTouchPoints', touch)
  set(window, 'matchMedia', () => ({ matches: installed }))
  for (const [on, name] of [[navigator, 'serviceWorker'], [window, 'PushManager'], [window, 'Notification']] as const)
    delete (on as unknown as Record<string, unknown>)[name]
  if (!push) return
  const registration = { pushManager }
  set(navigator, 'serviceWorker', {
    register: jest.fn().mockResolvedValue(registration),
    getRegistration: jest.fn().mockResolvedValue(registration),
    ready: Promise.resolve(registration),
  })
  set(window, 'PushManager', class {})
  set(window, 'Notification', { permission, requestPermission })
}

beforeEach(() => {
  localStorage.clear()
  sub = null
  requestPermission = jest.fn().mockResolvedValue('granted')
  pushManager = {
    getSubscription: jest.fn(async () => sub),
    subscribe: jest.fn(async () => (sub = subscription('https://fcm.googleapis.com/fcm/send/new'))),
  }
  server.state.mockReset().mockResolvedValue({ available: true, public_key: KEY })
  server.turnOn.mockReset().mockResolvedValue(undefined)
  server.turnOff.mockReset().mockResolvedValue(undefined)
  server.check.mockReset().mockResolvedValue({ on: true })
  browser()
})

describe('what this browser can do', () => {
  it.each([
    ['Chrome on a phone', { ua: PIXEL }, 'ok', 'phone'],
    ['Safari on an iPhone', { ua: IPHONE, push: false }, 'home-screen', 'phone'],
    ['Safari on an iPad, which calls itself a Mac', { ua: MAC, push: false }, 'home-screen', 'iPad'],
    ['the iPhone Home Screen app', { ua: IPHONE }, 'ok', 'phone'],
    ['an iPhone too old for it', { ua: IPHONE.replace('18_6', '16_3'), push: false }, 'unsupported', 'phone'],
    ['an old Mac', { ua: MAC, push: false, touch: 0 }, 'unsupported', 'computer'],
    ['Edge on Windows, which needs Microsoft', { ua: EDGE, touch: 0 }, 'unsupported', 'computer'],
  ])('%s', (_, setup, support, word) => {
    browser(setup)
    expect([pushSupport(), deviceWord()]).toEqual([support, word])
  })
})

describe('pushStatus', () => {
  it('is hidden when the server has nothing to offer', async () => {
    server.state.mockResolvedValue({ available: false, public_key: null })
    expect((await pushStatus()).state).toBe('hidden')
  })

  it('is on only when the server knows this browser too', async () => {
    browser({ permission: 'granted' })
    expect((await pushStatus()).state).toBe('off')
    sub = subscription()
    expect((await pushStatus()).state).toBe('on')
    server.check.mockResolvedValue({ on: false })
    expect((await pushStatus()).state).toBe('off')
  })

  it('says when the browser blocks it', async () => {
    browser({ permission: 'denied' })
    expect((await pushStatus()).state).toBe('blocked')
  })

  it('never asks for permission', async () => {
    await pushStatus()
    expect(requestPermission).not.toHaveBeenCalled()
  })
})

describe('turning it on and off', () => {
  it('asks, subscribes with the server’s key and tells the server', async () => {
    expect(await turnOn('u1', KEY)).toBe('on')
    expect(navigator.serviceWorker.register).toHaveBeenCalledWith('/sw.js')
    const options = pushManager.subscribe.mock.calls[0][0]
    expect(options.userVisibleOnly).toBe(true)
    expect([...options.applicationServerKey]).toEqual([1, 2, 3])
    expect(server.turnOn).toHaveBeenCalledWith(sub!.toJSON())
  })

  it.each([['denied', 'blocked'], ['default', 'off']])('permission %s: %s, and nothing is made', async (answer, state) => {
    requestPermission.mockResolvedValue(answer)
    expect(await turnOn('u1', KEY)).toBe(state)
    expect(pushManager.subscribe).not.toHaveBeenCalled()
  })

  it('leaves nothing behind when the server refuses', async () => {
    server.turnOn.mockRejectedValue(new Error('422'))
    await expect(turnOn('u1', KEY)).rejects.toThrow('422')
    expect(sub).toBeNull()
    await syncPush('u1', { newSignIn: false })
    expect(server.state).not.toHaveBeenCalled()
  })

  it('goes off here even when the server can’t be told', async () => {
    await turnOn('u1', KEY)
    server.turnOff.mockRejectedValue(new Error('offline'))
    await turnOff()
    expect(sub).toBeNull()
    expect(server.turnOff).toHaveBeenCalledWith('https://fcm.googleapis.com/fcm/send/new')
  })

  it('signing out ends it here without a call', async () => {
    await turnOn('u1', KEY)
    await forgetHere()
    expect(sub).toBeNull()
    expect(server.turnOff).not.toHaveBeenCalled()
  })
})

describe('syncPush', () => {
  beforeEach(async () => {
    await turnOn('u1', KEY)
    browser({ permission: 'granted' })
    server.turnOn.mockClear()
    pushManager.subscribe.mockClear()
  })

  it('does nothing where notices were never turned on', async () => {
    localStorage.clear()
    await syncPush('u1', { newSignIn: false })
    expect(server.state).not.toHaveBeenCalled()
  })

  it('moves a known one to this sign-in', async () => {
    await syncPush('u1', { newSignIn: true })
    expect(server.check).toHaveBeenCalledWith(sub!.endpoint)
    expect(server.turnOn).not.toHaveBeenCalled()
  })

  it('makes a lost one again', async () => {
    server.check.mockResolvedValue({ on: false })
    await syncPush('u1', { newSignIn: false })
    expect(server.turnOn).toHaveBeenCalledTimes(1)
  })

  it('replaces one made with an older key', async () => {
    const old = (sub = subscription('https://fcm.googleapis.com/fcm/send/old', [9, 9, 9]))
    await syncPush('u1', { newSignIn: false })
    expect(old.unsubscribe).toHaveBeenCalled()
    expect(server.turnOn).toHaveBeenCalledWith(expect.objectContaining({ endpoint: expect.stringContaining('/new') }))
  })

  it('does not bring one back after its session was ended', async () => {
    server.check.mockResolvedValue({ on: false })
    await syncPush('u1', { newSignIn: true })
    expect(sub).toBeNull()
    expect(server.turnOn).not.toHaveBeenCalled()
  })

  it('ends it when someone else signs in here', async () => {
    await syncPush('u2', { newSignIn: true })
    expect(sub).toBeNull()
    expect(server.turnOn).not.toHaveBeenCalled()
  })

  it('leaves it alone when the server can’t be reached', async () => {
    server.check.mockRejectedValue(new Error('offline'))
    await syncPush('u1', { newSignIn: true })
    expect(sub).not.toBeNull()
  })
})

import fs from 'fs'
import path from 'path'
import vm from 'vm'
import manifest from '@/app/manifest'

const PUBLIC = path.join(__dirname, '../../public')
const source = fs.readFileSync(path.join(PUBLIC, 'sw.js'), 'utf8')

type Handler = (event: Record<string, unknown>) => void

function load(windows: { url: string; focus: jest.Mock }[] = []) {
  const on: Record<string, Handler> = {}
  const showNotification = jest.fn().mockResolvedValue(undefined)
  const openWindow = jest.fn().mockResolvedValue(undefined)
  const self = {
    addEventListener: (name: string, handler: Handler) => {
      on[name] = handler
    },
    skipWaiting: jest.fn(),
    registration: { showNotification },
    clients: { claim: jest.fn(), matchAll: jest.fn().mockResolvedValue(windows), openWindow },
  }
  vm.runInNewContext(source, { self, URL })
  const fire = async (name: string, event: Record<string, unknown> = {}) => {
    let work: unknown
    on[name]({ ...event, waitUntil: (p: unknown) => (work = p) })
    await work
  }
  return { on, fire, showNotification, openWindow }
}

describe('sw.js', () => {
  it('keeps no page or photo: it never handles requests or a cache', () => {
    expect(Object.keys(load().on).sort()).toEqual(['activate', 'install', 'notificationclick', 'push'])
    const code = source.replace(/\/\/.*$/gm, '')
    expect(code).not.toMatch(/caches|fetch|indexedDB|importScripts/)
  })

  it('shows what the server said, and buzzes for a second one', async () => {
    const { fire, showNotification } = load()
    await fire('push', { data: { json: () => ({ title: 'A new entry from Dad' }) } })
    expect(showNotification).toHaveBeenCalledWith(
      'A new entry from Dad',
      expect.objectContaining({ tag: 'A new entry from Dad', renotify: true }),
    )
  })

  it.each([
    ['no data', {}],
    ['not JSON', { data: { json: () => { throw new Error('bad') } } }],
    ['no title', { data: { json: () => ({}) } }],
  ])('shows something with %s', async (_, event) => {
    const { fire, showNotification } = load()
    await fire('push', event)
    expect(showNotification).toHaveBeenCalledWith('A new entry on Perfect Day', expect.anything())
  })

  it('a tap opens the Feed, never moving a page someone may be writing on', async () => {
    const writing = { url: 'https://perfectday.example/entries/1/edit', focus: jest.fn() }
    const { fire, openWindow } = load([writing])
    const close = jest.fn()
    await fire('notificationclick', { notification: { close } })
    expect(close).toHaveBeenCalled()
    expect(openWindow).toHaveBeenCalledWith('/feed')
    expect(writing.focus).not.toHaveBeenCalled()
  })

  it('a tap goes back to a Feed that is already open', async () => {
    const feed = { url: 'https://perfectday.example/feed', focus: jest.fn() }
    const { fire, openWindow } = load([feed])
    await fire('notificationclick', { notification: { close: jest.fn() } })
    expect(feed.focus).toHaveBeenCalled()
    expect(openWindow).not.toHaveBeenCalled()
  })
})

describe('the web app manifest', () => {
  it('names icons that exist, in the size it says', () => {
    const { icons, display } = manifest()
    expect(display).toBe('standalone')
    for (const { src, sizes } of icons!) {
      const png = fs.readFileSync(path.join(PUBLIC, src))
      expect(`${png.readUInt32BE(16)}x${png.readUInt32BE(20)}`).toBe(sizes)
    }
  })
})

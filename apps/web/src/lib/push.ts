import { api } from '@/lib/api'

/**
 * Phone notices in this browser (docs/superpowers/specs/2026-12-22-phone-notices-design.md).
 * The browser keeps a subscription, the server a copy of it that belongs to one sign-in.
 */

/** Set to the person's id where they turned notices on: lets a lost subscription be made again. */
const ON_FOR = 'phone-notices-on'
const WORKER = '/sw.js'

export type PushState =
  | 'hidden' // the server has no key, or nobody shares a diary with this person
  | 'unsupported'
  | 'home-screen' // an iPhone or iPad browser: only the Home Screen app gets notices
  | 'blocked'
  | 'off'
  | 'on'

export interface PushStatus {
  state: PushState
  publicKey: string
}

const isIPad = () =>
  /iPad/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1)

/** What to call the thing in someone's hands. */
export function deviceWord(): string {
  if (isIPad()) return 'iPad'
  if (/Mobi/.test(navigator.userAgent)) return 'phone'
  return /Android/.test(navigator.userAgent) ? 'tablet' : 'computer'
}

export function pushSupport(): 'ok' | 'home-screen' | 'unsupported' {
  // Edge on a computer goes through Microsoft, which we don't use.
  if (/ Edg\//.test(navigator.userAgent)) return 'unsupported'
  if ('serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window) return 'ok'
  const ios = /OS (\d+)_(\d+)/.exec(navigator.userAgent)
  if (ios && Number(ios[1]) * 100 + Number(ios[2]) < 1604) return 'unsupported' // from iOS 16.4 on
  const installed = window.matchMedia?.('(display-mode: standalone)').matches
  return (/iPhone|iPod/.test(navigator.userAgent) || isIPad()) && !installed ? 'home-screen' : 'unsupported'
}

function onFor(): string | null {
  try {
    return localStorage.getItem(ON_FOR)
  } catch {
    return null
  }
}

function setOnFor(userId: string | null) {
  try {
    if (userId) localStorage.setItem(ON_FOR, userId)
    else localStorage.removeItem(ON_FOR)
  } catch {}
}

const bytes = (base64url: string) =>
  Uint8Array.from(atob(base64url.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0))

async function current(): Promise<PushSubscription | null> {
  const registration = await navigator.serviceWorker.getRegistration('/')
  return (await registration?.pushManager.getSubscription()) ?? null
}

/** Whether a subscription was made with the server's key of today. */
function madeWith(sub: PushSubscription, publicKey: string): boolean {
  const key = sub.options?.applicationServerKey
  if (!key) return true // the browser doesn't say
  const [a, b] = [new Uint8Array(key), bytes(publicKey)]
  return a.length === b.length && a.every((x, i) => x === b[i])
}

async function subscribe(userId: string, publicKey: string): Promise<void> {
  await navigator.serviceWorker.register(WORKER)
  const { pushManager } = await navigator.serviceWorker.ready
  let sub = await pushManager.getSubscription()
  if (sub && !madeWith(sub, publicKey)) {
    await sub.unsubscribe()
    sub = null
  }
  sub ??= await pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(publicKey) })
  try {
    await api.push.turnOn(sub.toJSON())
  } catch (e) {
    await sub.unsubscribe().catch(() => {})
    throw e
  }
  setOnFor(userId)
}

/** Call straight from a tap: browsers only ask for permission then. Throws if it didn't work. */
export async function turnOn(userId: string, publicKey: string): Promise<PushState> {
  const permission = await Notification.requestPermission()
  if (permission !== 'granted') return permission === 'denied' ? 'blocked' : 'off'
  await subscribe(userId, publicKey)
  return 'on'
}

/** Ends notices in this browser; gives the push address it had. */
export async function forgetHere(): Promise<string | null> {
  setOnFor(null)
  if (pushSupport() !== 'ok') return null
  const sub = await current()
  if (!sub) return null
  const { endpoint } = sub
  await sub.unsubscribe()
  return endpoint
}

/** Off here first, so it works without a connection; the server drops a dead address by itself. */
export async function turnOff(): Promise<void> {
  const endpoint = await forgetHere()
  if (endpoint) await api.push.turnOff(endpoint).catch(() => {})
}

let syncing: Promise<void> = Promise.resolve()

export async function pushStatus(): Promise<PushStatus> {
  await syncing
  const { available, public_key } = await api.push.state()
  if (!available || !public_key) return { state: 'hidden', publicKey: '' }
  const at = (state: PushState) => ({ state, publicKey: public_key })
  const support = pushSupport()
  if (support !== 'ok') return at(support)
  if (Notification.permission === 'denied') return at('blocked')
  const sub = Notification.permission === 'granted' ? await current() : null
  return at(sub && (await api.push.check(sub.endpoint)).on ? 'on' : 'off')
}

/**
 * Once per page load or sign-in, for a browser where notices were turned on: keeps the server's
 * copy with this sign-in, and makes a lost one again. After a new sign-in an unknown one is
 * not brought back: the old session was ended on purpose ("Log out on all devices").
 */
export function syncPush(userId: string, { newSignIn }: { newSignIn: boolean }): Promise<void> {
  const owner = onFor()
  if (!owner) return Promise.resolve()
  syncing = sync(userId, owner, newSignIn).catch(() => {}) // the next visit tries again
  return syncing
}

async function sync(userId: string, owner: string, newSignIn: boolean) {
  if (pushSupport() !== 'ok') return
  if (owner !== userId) return void (await forgetHere()) // someone else signed in here
  if (Notification.permission !== 'granted') return
  const { available, public_key } = await api.push.state()
  if (!available || !public_key) return
  const sub = await current()
  if (sub && madeWith(sub, public_key) && (await api.push.check(sub.endpoint)).on) return
  if (newSignIn) return void (await forgetHere())
  await subscribe(userId, public_key)
}

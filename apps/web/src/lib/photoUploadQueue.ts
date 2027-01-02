import { api, ApiError, getTokenSubject } from './api'
import { limitMessage } from './plan'
import { createScreenLock } from './screenLock'

/**
 * Several photos from one pick (tracker row 104) that finish by themselves: at most
 * MAX_CONCURRENT at once, and one that is interrupted (a locked phone, another app, a dead
 * spot) goes again on its own. A real refusal (too large, not a photo, the plan, signed
 * out) stays refused, with Try again.
 *
 * Plain code, not a component: moving to another screen in the app must not drop the
 * photos, so neither the queue nor the guards around it stop when the page's React tree
 * goes. Closing the tab does lose them, hence the browser's leave prompt. The photos are
 * never kept in the browser's storage.
 * Design: docs/superpowers/specs/2026-12-22-uploads-that-finish-design.md
 */

export const MAX_CONCURRENT = 3
export const MAX_BYTES = 52428800 // 50 MB, the API's limit
export const TOO_BIG = 'This photo is over 50 MB.'
export const UPLOAD_INTERRUPTED = "The upload didn't finish. Check your connection and try again."

/** How long an interrupted photo waits before each try of its own; one try per pause. */
export const RETRY_PAUSES_MS = [2000, 5000, 15000, 30000, 60000]
export const MAX_AUTO_TRIES = RETRY_PAUSES_MS.length
/** After the network or the person is back: a moment for the connection to settle. */
export const RETURN_PAUSE_MS = 1000
/** "Too many photos" (429) without a Retry-After, and how often one photo puts up with it. */
export const BUSY_WAIT_MS = 30000
const MAX_BUSY_WAITS = 20
/** The screen is let go when no photo has moved for this long. */
export const SCREEN_IDLE_MS = 300000

// 408 and the gateway's "can't reach the app" answers (502-504, Cloudflare's 520-524): the
// photo was not refused, the way there was broken. A deploy looks like this for a minute.
const INTERRUPTED_STATUS = new Set([408, 502, 503, 504, 520, 521, 522, 523, 524])

export function isInterrupted(e: unknown): boolean {
  if (e instanceof ApiError) return INTERRUPTED_STATUS.has(e.status)
  // fetch() rejects with a TypeError when the connection fails; the upload has its own words.
  return e instanceof TypeError || (e instanceof Error && e.message.startsWith('upload '))
}

export function friendlyUploadError(e: unknown): string {
  const limit = limitMessage(e)
  if (limit) return limit
  if (isInterrupted(e)) return UPLOAD_INTERRUPTED
  if (e instanceof ApiError) {
    if (e.status === 413 || e.code === 'size_exceeds_limit') return TOO_BIG
    if (e.status === 415 || e.code === 'unsupported_mime') return "This file isn't a photo we can use."
    if (e.status === 401 || e.code === 'unauthorized') return "You've been signed out. Sign in again and try."
    if (e.status === 429) return 'Too many photos at once. Try again later.'
  } else if (e instanceof Error && e.message === 'unauthorized') {
    return "You've been signed out. Sign in again and try."
  }
  return "Couldn't add this photo."
}

export type UploadItem = {
  id: number
  file: File
  /** `waiting`: interrupted, and going again by itself. */
  status: 'queued' | 'uploading' | 'waiting' | 'done' | 'error'
  /** What a `waiting` photo waits for: a short pause, the network (or the page being back
   * on screen), or the server, which has had enough photos for now. */
  waitingFor?: 'pause' | 'network' | 'busy'
  progress: number
  error?: string
  /** An `error` that was an interruption: leaving the page would lose the photo. */
  interrupted?: boolean
  /** A `done` photo that the person had already, so it was not stored again: it is in their
   * `library`, was `added` to the entry from there, or was on the `entry` too. */
  already?: 'library' | 'added' | 'entry'
}

export interface UploadQueueOptions {
  /** The entry the photos are for: they need room on its diary owner's plan. A photo keeps the
   * one that was set when it was picked. */
  entryId?: string
  /** Runs after a photo uploads, e.g. attaching it to an entry; says whether it was there
   * already. A throw marks the row failed; trying again then repeats only this step, not the
   * upload. A photo keeps the one that was set when it was picked. */
  afterUpload?: (photoId: string) => Promise<boolean>
  /** Runs after at least one photo finished, once nothing more is about to happen: the rest
   * are done or refused, or the server has asked for a long wait. */
  onSettled: () => void | Promise<void>
}

/** What the queue knows about a photo it still has to deliver. */
type Job = {
  file: File
  /** Sent with every try, so the server stores the photo once even if an answer was lost. */
  uploadId: string
  /** The account that picked it. */
  owner: string | null
  entryId?: string
  afterUpload?: (photoId: string) => Promise<boolean>
  /** Set once uploaded: only `afterUpload` is left. */
  photoId?: string
  /** The person had this photo before this pick. */
  hadIt?: boolean
  /** `afterUpload` ran before, and may have worked although its answer was lost. */
  attachTried?: boolean
  /** A try was cut off, so the photo may have arrived all the same: ask before resending. */
  cutOff?: boolean
  autoTries: number
  busyWaits: number
  timer?: ReturnType<typeof setTimeout>
}

/** crypto.randomUUID exists only on https and localhost; a phone on the dev machine has neither. */
export function newUploadId(): string {
  const b = crypto.getRandomValues(new Uint8Array(16))
  b[6] = (b[6] & 0x0f) | 0x40
  b[8] = (b[8] & 0x3f) | 0x80
  const hex = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('')
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-')
}

const onScreen = () => document.visibilityState === 'visible'
/** Whether sending has a chance: there is a network, and the phone lets a page on screen work. */
export const canTry = () => navigator.onLine && onScreen()

export function createPhotoUploadQueue() {
  let items: UploadItem[] = []
  let options: UploadQueueOptions = { onSettled: () => {} }
  let mounted = false
  let nextId = 1
  const listeners = new Set<() => void>()
  const jobs = new Map<number, Job>()

  // One queue and one pool, so at most MAX_CONCURRENT uploads run at once no matter how many
  // picks or retries happen.
  const queue: number[] = []
  const active = new Set<number>()
  let anyDone = false

  // Set while the server says "too many": nothing is sent until then.
  let busyTimer: ReturnType<typeof setTimeout> | undefined
  let busyUntil = 0

  const screen = createScreenLock()
  let guarding = false
  let lastMove = 0
  let idleTimer: ReturnType<typeof setTimeout> | undefined

  function patch(id: number, change: Partial<UploadItem>) {
    items = items.map((it) => (it.id === id ? { ...it, ...change } : it))
    changed()
  }

  function changed() {
    guard()
    listeners.forEach((l) => l())
  }

  // ---- Around the queue: the leave prompt, the screen, and hearing that we are back. ----

  const underWay = (it: UploadItem) => it.status === 'queued' || it.status === 'uploading' || it.status === 'waiting'

  function askBeforeLeaving(e: BeforeUnloadEvent) {
    e.preventDefault()
  }

  function guard() {
    const unfinished = items.some((it) => underWay(it) || (mounted && it.interrupted))
    if (unfinished !== guarding) {
      guarding = unfinished
      if (unfinished) {
        window.addEventListener('beforeunload', askBeforeLeaving)
        window.addEventListener('online', back)
        document.addEventListener('visibilitychange', back)
      } else {
        window.removeEventListener('beforeunload', askBeforeLeaving)
        window.removeEventListener('online', back)
        document.removeEventListener('visibilitychange', back)
      }
    }
    // Not while waiting for a network or a server that may take hours.
    const moving =
      busyTimer === undefined &&
      items.some((it) => underWay(it) && it.waitingFor !== 'network') &&
      Date.now() - lastMove < SCREEN_IDLE_MS
    screen.want(moving)
    if (moving && idleTimer === undefined) {
      idleTimer = setTimeout(() => {
        idleTimer = undefined
        guard()
      }, lastMove + SCREEN_IDLE_MS - Date.now())
    } else if (!moving && idleTimer !== undefined) {
      clearTimeout(idleTimer)
      idleTimer = undefined
    }
  }

  function back() {
    if (onScreen()) screen.onVisible()
    if (!canTry()) return
    for (const it of items) {
      if (it.status === 'waiting' && it.waitingFor !== 'busy') tryAfter(it.id, RETURN_PAUSE_MS)
    }
  }

  // ---- The queue. ----

  function tryAfter(id: number, ms: number) {
    const job = jobs.get(id)
    if (!job) return
    clearTimeout(job.timer)
    patch(id, { status: 'waiting', waitingFor: 'pause' })
    job.timer = setTimeout(() => {
      job.timer = undefined
      if (!canTry()) {
        patch(id, { waitingFor: 'network' })
        return
      }
      job.autoTries++
      enqueue([id])
    }, ms)
  }

  function failed(id: number, job: Job, e: unknown) {
    if (e instanceof ApiError && e.status === 429 && job.busyWaits < MAX_BUSY_WAITS) {
      job.busyWaits++
      // The server is there: what looked like dropped connections was probably this limit.
      job.autoTries = 0
      queue.unshift(id)
      busyUntil = Math.max(busyUntil, Date.now() + (e.retryAfter !== undefined ? e.retryAfter * 1000 : BUSY_WAIT_MS))
      waitUntilNotBusy()
      patch(id, { status: 'waiting', waitingFor: 'busy' })
      return
    }
    const interrupted = isInterrupted(e)
    if (interrupted) job.cutOff = true
    if (interrupted && job.autoTries < MAX_AUTO_TRIES) {
      if (canTry()) {
        const asked = e instanceof ApiError ? (e.retryAfter ?? 0) * 1000 : 0
        tryAfter(id, Math.max(RETRY_PAUSES_MS[job.autoTries], asked))
      } else patch(id, { status: 'waiting', waitingFor: 'network' })
      return
    }
    patch(id, { status: 'error', error: friendlyUploadError(e), interrupted })
  }

  function waitUntilNotBusy() {
    clearTimeout(busyTimer)
    busyTimer = setTimeout(() => {
      busyTimer = undefined
      pump()
    }, busyUntil - Date.now())
  }

  async function run(id: number, job: Job) {
    try {
      const ids = { uploadId: job.uploadId, owner: job.owner }
      if (!job.photoId && job.cutOff) job.photoId = (await api.photos.findUpload(ids))?.id
      if (!job.photoId) {
        const photo = await api.photos.upload(
          job.file,
          (progress) => {
            lastMove = Date.now()
            patch(id, { progress })
          },
          { ...ids, entryId: job.entryId },
        )
        job.photoId = photo.id
        job.hadIt = photo.already_in_library
      }
      let already: UploadItem['already'] = job.hadIt ? 'library' : undefined
      if (job.afterUpload) {
        const triedBefore = job.attachTried
        job.attachTried = true
        const wasThere = await job.afterUpload(job.photoId)
        // After a lost answer "it was there" may be our own doing: then it was added.
        if (job.hadIt) already = wasThere && !triedBefore ? 'entry' : 'added'
      }
      anyDone = true
      jobs.delete(id)
      patch(id, { status: 'done', progress: 1, already })
    } catch (e) {
      // The remembered photo is gone: the next try must upload afresh.
      if (e instanceof ApiError && e.status === 404 && e.code === 'photo_not_found') job.photoId = undefined
      failed(id, job, e)
    } finally {
      active.delete(id)
      pump()
      const heldByServer = (it: UploadItem) =>
        busyTimer !== undefined && (it.status === 'queued' || it.waitingFor === 'busy')
      if (anyDone && !items.some((it) => underWay(it) && !heldByServer(it))) {
        anyDone = false
        try {
          await options.onSettled()
        } catch {
          /* the photos are stored; the list refreshes on next load */
        }
      }
    }
  }

  function pump() {
    while (busyTimer === undefined && active.size < MAX_CONCURRENT && queue.length > 0) {
      const id = queue.shift()!
      const job = jobs.get(id)!
      active.add(id)
      lastMove = Date.now()
      patch(id, { status: 'uploading', waitingFor: undefined, progress: job.photoId ? 1 : 0, error: undefined, interrupted: undefined })
      void run(id, job)
    }
  }

  function enqueue(ids: number[]) {
    // A photo already waiting its turn or uploading must not be queued a second time.
    for (const id of ids) if (jobs.has(id) && !queue.includes(id) && !active.has(id)) queue.push(id)
    pump()
  }

  /** Queue the picked files; one over 50 MB fails on its own row and is never sent. */
  function addFiles(files: File[]) {
    if (files.length === 0) return
    const owner = getTokenSubject()
    const ids: number[] = []
    const added: UploadItem[] = files.map((file) => {
      const id = nextId++
      if (file.size > MAX_BYTES) return { id, file, status: 'error', progress: 0, error: TOO_BIG }
      jobs.set(id, { file, uploadId: newUploadId(), owner, entryId: options.entryId, afterUpload: options.afterUpload, autoTries: 0, busyWaits: 0 })
      ids.push(id)
      return { id, file, status: 'queued', progress: 0 }
    })
    items = [...items, ...added]
    lastMove = Date.now()
    changed()
    enqueue(ids)
  }

  /** The person tapped Try again (or Try now): at once, with all its own tries back. */
  function retry(id: number) {
    const job = jobs.get(id)
    if (!job || active.has(id) || queue.includes(id)) return
    clearTimeout(job.timer)
    job.timer = undefined
    job.autoTries = 0
    job.busyWaits = 0
    // Hides the button at once, so a second tap can't queue it again.
    patch(id, { status: 'queued', waitingFor: undefined, error: undefined, interrupted: undefined })
    enqueue([id])
  }

  return {
    addFiles,
    retry,
    getItems: () => items,
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => void listeners.delete(listener)
    },
    setOptions(next: UploadQueueOptions) {
      options = next
    },
    /** The rows are on screen. Returns what to call when they no longer are. */
    mount() {
      mounted = true
      guard()
      return () => {
        mounted = false
        guard()
      }
    },
  }
}

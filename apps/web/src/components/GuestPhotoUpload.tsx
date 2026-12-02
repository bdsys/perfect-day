'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, parseApiError } from '@/lib/api'
import {
  NAME_COPY,
  guestPhotoErrorMessage,
  isGuestCode,
} from '@/lib/guestPhotoErrors'

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const STORAGE_KEY = 'pd-photo-senders'
const BUSY_RETRIES = 5
const DEFAULT_RETRY_SECONDS = 5
// "Getting ready…" polls every 3 s; after a failed poll (a 429 is likely at a party: the
// list's per-IP limit is shared by everyone on one Wi-Fi) it waits 6, then 12 s. It gives
// up after about 2 minutes and offers "Check again".
const POLL_MS = 3000
const POLL_MAX_MS = 12000
const POLL_GIVE_UP_MS = 120000
// A thumbnail that fails to load is asked for again, with the same backoff, a few times.
const THUMB_TRIES = 5
// After these the rest of the pick would fail the same way.
const STOP_CODES = ['diary_full', 'sender_full', 'link_full', 'photos_closed', 'link_inactive', 'sender_not_found']

type Secrets = Record<string, string>

function readSecrets(): Secrets {
  try {
    const v = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}')
    return v && typeof v === 'object' && !Array.isArray(v) ? v : {}
  } catch {
    return {}
  }
}

function writeSecrets(v: Secrets) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(v))
  } catch {
    // Private mode or blocked storage: sending still works, the link just isn't remembered.
  }
}

interface MyPhoto {
  id: string
  status: 'processing' | 'ready' | 'failed' | 'added'
  created_at: string
}

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))

export interface GuestPhotoUploadProps {
  token: string
  sharedBy: string | null
  open: boolean
  closedNote?: string
  /** Show only a returning sender's own photos (a cancelled invitation): nothing at all
   * for someone without a secret or once they have no photos here. */
  onlyOwn?: boolean
}

const nextDelay = (ms: number) => Math.min(ms * 2, POLL_MAX_MS)

export default function GuestPhotoUpload({ token, sharedBy, open, closedNote, onlyOwn = false }: GuestPhotoUploadProps) {
  const [secret, setSecret] = useState<string | null>(null)
  const [photos, setPhotos] = useState<MyPhoto[]>([])
  const [name, setName] = useState('')
  const [progress, setProgress] = useState<{ at: number; total: number } | null>(null)
  const [errors, setErrors] = useState<string[]>([])
  const [justMade, setJustMade] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [thumbs, setThumbs] = useState<Record<string, string>>({})
  const urls = useRef<Record<string, string>>({})
  const asked = useRef<Set<string>>(new Set())
  const alive = useRef(true)
  const [pollTick, setPollTick] = useState(0)
  const [pollStopped, setPollStopped] = useState(false)
  const pollDelay = useRef(POLL_MS)
  const pollSince = useRef<number | null>(null)
  const [thumbTick, setThumbTick] = useState(0)
  const thumbFails = useRef<Record<string, number>>({})
  const thumbTimers = useRef<Set<ReturnType<typeof setTimeout>>>(new Set())

  const base = `${API_BASE}/v1/public/${encodeURIComponent(token)}`

  const forget = useCallback(() => {
    const next = { ...readSecrets() }
    delete next[token]
    writeSecrets(next)
    setSecret(null)
    setPhotos([])
  }, [token])

  /** Reload the sender's photos; true when the list came back. */
  const refresh = useCallback(
    async (s: string): Promise<boolean> => {
      try {
        const res = await fetch(`${base}/photos`, { headers: { 'X-Photo-Secret': s }, cache: 'no-store' })
        if (!res.ok) throw await parseApiError(res)
        const body: { name?: string; photos: MyPhoto[] } = await res.json()
        if (!alive.current) return true
        setPhotos(body.photos)
        if (body.name) setName((n) => n || body.name!)
        return true
      } catch (e) {
        if (alive.current && isGuestCode(e, 'sender_not_found')) forget()
        // Anything else: keep what is on screen; the next poll or pick tries again.
        return false
      }
    },
    [base, forget],
  )

  const restartPolling = useCallback(() => {
    pollDelay.current = POLL_MS
    pollSince.current = null
    setPollStopped(false)
  }, [])

  // Read the hash and storage after mount so the server HTML and the first client render match.
  useEffect(() => {
    alive.current = true
    let found: string | null = null
    try {
      found = new URLSearchParams(window.location.hash.slice(1)).get('photos')
    } catch {
      found = null
    }
    if (found) {
      writeSecrets({ ...readSecrets(), [token]: found })
      // Out of the address bar, so a screenshot or a shared tab doesn't carry it.
      window.history.replaceState(null, '', window.location.pathname)
    } else {
      found = readSecrets()[token] ?? null
    }
    if (found) {
      setSecret(found)
      void refresh(found)
    }
    return () => {
      alive.current = false
    }
  }, [token, refresh])

  // Poll while any photo is still being prepared. Each poll, whether it worked or not,
  // bumps pollTick, which schedules the next one: one failed poll never stops it.
  const waiting = photos.some((p) => p.status === 'processing')
  useEffect(() => {
    if (!secret || !waiting) {
      pollDelay.current = POLL_MS
      pollSince.current = null
      return
    }
    if (pollStopped) return
    pollSince.current ??= Date.now()
    if (Date.now() - pollSince.current >= POLL_GIVE_UP_MS) {
      setPollStopped(true)
      return
    }
    const t = setTimeout(async () => {
      const ok = await refresh(secret)
      pollDelay.current = ok ? POLL_MS : nextDelay(pollDelay.current)
      if (alive.current) setPollTick((n) => n + 1)
    }, pollDelay.current)
    return () => clearTimeout(t)
  }, [secret, waiting, pollTick, pollStopped, refresh])

  // Thumbnails: fetched with the header, shown as object URLs, revoked when the photo goes or on unmount.
  useEffect(() => {
    if (!secret) return
    const ids = new Set(photos.map((p) => p.id))
    for (const id of Object.keys(urls.current)) {
      if (!ids.has(id)) {
        URL.revokeObjectURL(urls.current[id])
        delete urls.current[id]
        asked.current.delete(id)
        delete thumbFails.current[id]
        setThumbs((t) => Object.fromEntries(Object.entries(t).filter(([k]) => k !== id)))
      }
    }
    for (const p of photos) {
      if ((p.status !== 'ready' && p.status !== 'added') || asked.current.has(p.id)) continue
      asked.current.add(p.id)
      void (async () => {
        try {
          const res = await fetch(`${base}/photos/${encodeURIComponent(p.id)}/thumb`, {
            headers: { 'X-Photo-Secret': secret },
          })
          if (!res.ok) throw new Error('thumb')
          const url = URL.createObjectURL(await res.blob())
          if (!alive.current) {
            URL.revokeObjectURL(url)
            return
          }
          urls.current[p.id] = url
          setThumbs((t) => ({ ...t, [p.id]: url }))
        } catch {
          // Try again after a while (or on the next list change), a few times at most.
          const fails = (thumbFails.current[p.id] ?? 0) + 1
          thumbFails.current[p.id] = fails
          if (fails >= THUMB_TRIES || !alive.current) return
          asked.current.delete(p.id)
          const t = setTimeout(() => {
            thumbTimers.current.delete(t)
            if (alive.current) setThumbTick((n) => n + 1)
          }, Math.min(POLL_MS * 2 ** (fails - 1), POLL_MAX_MS))
          thumbTimers.current.add(t)
        }
      })()
    }
  }, [photos, secret, base, thumbTick])

  useEffect(() => {
    const held = urls.current
    const timers = thumbTimers.current
    return () => {
      for (const u of Object.values(held)) URL.revokeObjectURL(u)
      for (const t of timers) clearTimeout(t)
    }
  }, [])

  async function sendOne(file: File, s: string): Promise<void> {
    for (let attempt = 0; ; attempt++) {
      const res = await fetch(`${base}/photos`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream', 'X-Photo-Secret': s },
        body: file,
      })
      if (res.ok) return
      const err = await parseApiError(res)
      if (res.status === 503 && isGuestCode(err, 'busy')) {
        if (attempt >= BUSY_RETRIES) throw err
        const secs = Number(res.headers?.get?.('Retry-After'))
        await sleep((Number.isFinite(secs) && secs > 0 ? secs : DEFAULT_RETRY_SECONDS) * 1000)
        continue
      }
      throw err
    }
  }

  async function onPick(list: FileList | null, input: HTMLInputElement) {
    const picked = list ? Array.from(list) : []
    input.value = ''
    if (picked.length === 0 || progress) return
    setErrors([])
    setCopied(false)
    let s = secret
    const trimmed = name.trim()
    if (!s) {
      if (trimmed.length < 1 || trimmed.length > 60) {
        setErrors([NAME_COPY])
        return
      }
      setProgress({ at: 1, total: picked.length })
      try {
        const res = await fetch(`${base}/photo-senders`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: trimmed }),
        })
        if (!res.ok) throw await parseApiError(res)
        const made: { secret: string } = await res.json()
        s = made.secret
        writeSecrets({ ...readSecrets(), [token]: s })
        setSecret(s)
        setJustMade(`${window.location.origin}/p/${token}#photos=${s}`)
      } catch (e) {
        setErrors([guestPhotoErrorMessage(e)])
        setProgress(null)
        return
      }
    }
    const failed: string[] = []
    for (let i = 0; i < picked.length; i++) {
      setProgress({ at: i + 1, total: picked.length })
      try {
        await sendOne(picked[i], s)
      } catch (e) {
        const copy = guestPhotoErrorMessage(e)
        failed.push(picked.length > 1 ? `${picked[i].name}: ${copy}` : copy)
        // A 429 means this IP is over its hourly limit: the rest would be refused too.
        if (e instanceof ApiError && (e.status === 429 || STOP_CODES.some((c) => isGuestCode(e, c)))) {
          if (isGuestCode(e, 'sender_not_found')) forget()
          break
        }
      }
    }
    if (!alive.current) return
    setErrors(failed)
    setProgress(null)
    restartPolling()
    await refresh(s)
  }

  function checkAgain() {
    if (!secret) return
    restartPolling()
    void (async () => {
      const ok = await refresh(secret)
      if (!ok) pollDelay.current = nextDelay(pollDelay.current)
      if (alive.current) setPollTick((n) => n + 1)
    })()
  }

  async function remove(id: string) {
    if (!secret) return
    setErrors([])
    try {
      const res = await fetch(`${base}/photos/${encodeURIComponent(id)}`, {
        method: 'DELETE',
        headers: { 'X-Photo-Secret': secret },
      })
      if (!res.ok) throw await parseApiError(res)
    } catch (e) {
      if (isGuestCode(e, 'photo_kept')) {
        await refresh(secret)
        return
      }
      setErrors([guestPhotoErrorMessage(e)])
      return
    }
    setPhotos((ps) => ps.filter((p) => p.id !== id))
  }

  async function copy() {
    if (!justMade) return
    try {
      await navigator.clipboard.writeText(justMade)
      setCopied(true)
    } catch {
      // The link is on screen to copy by hand.
    }
  }

  const privacy = sharedBy
    ? `Only ${sharedBy} and the people helping keep this diary will see your photos. They may be added to a private family diary.`
    : 'Only the family who asked will see your photos. They may be added to a private family diary.'

  if (onlyOwn && (!secret || photos.length === 0)) return null

  return (
    <section aria-label="Add your photos">
      <h2>Add your photos</h2>
      <p>{privacy}</p>
      {open ? (
        <div>
          {!secret && (
            <p>
              <label>
                Your name for these photos
                <input
                  type="text"
                  value={name}
                  maxLength={60}
                  autoComplete="name"
                  onChange={(e) => setName(e.target.value)}
                  style={{ display: 'block' }}
                />
              </label>
            </p>
          )}
          <label className="btn btn-secondary" style={{ display: 'inline-block' }}>
            Choose photos
            <input
              type="file"
              accept="image/*"
              multiple
              disabled={progress !== null}
              onChange={(e) => void onPick(e.target.files, e.target)}
              style={{ position: 'absolute', opacity: 0, width: 1, height: 1 }}
            />
          </label>
        </div>
      ) : (
        closedNote && !onlyOwn && <p>{closedNote}</p>
      )}
      {progress && <p role="status">{`Sending ${progress.at} of ${progress.total}…`}</p>}
      {errors.map((m, i) => (
        <p key={i} role="alert" className="error-message">{m}</p>
      ))}
      {justMade && (
        <div>
          <p>Keep this link to see or delete the photos you sent:</p>
          <p>Don&apos;t share it: it opens the photos you sent.</p>
          <p style={{ wordBreak: 'break-all' }}>{justMade}</p>
          <button type="button" className="btn btn-secondary" onClick={copy}>Copy</button>
          {copied && <span role="status"> Copied</span>}
        </div>
      )}
      {photos.length > 0 && (
        <ul style={{ listStyle: 'none', padding: 0, display: 'grid', gap: '0.75rem' }}>
          {photos.map((p) => (
            <li key={p.id} style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
              {thumbs[p.id] ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={thumbs[p.id]} alt="A photo you sent" width={96} height={96} style={{ objectFit: 'cover' }} />
              ) : null}
              {p.status === 'processing' && <span>Getting ready…</span>}
              {p.status === 'failed' && <span>We couldn&apos;t use this one.</span>}
              {p.status === 'added' && <span>Kept</span>}
              {(p.status === 'ready' || p.status === 'failed') && (
                <button type="button" className="btn btn-secondary" onClick={() => void remove(p.id)}>
                  Delete
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {pollStopped && waiting && (
        <button type="button" className="btn btn-secondary" onClick={checkAgain}>
          Check again
        </button>
      )}
    </section>
  )
}

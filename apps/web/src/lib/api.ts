import { postForFile } from './postForFile'
import type { Theme } from './theme'

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'

export type TokenPair = { access_token: string }

// ---------------------------------------------------------------------------
// Auth helpers
// ---------------------------------------------------------------------------

let _accessToken: string | null = null
/** Whose token it is; null when signed out or unreadable. */
let _tokenSubject: string | null = null
/** When it runs out by this device's clock; null when unknown. */
let _tokenEndsAt: number | null = null

/** A token this close to its end is refreshed before an upload, not after it is refused. */
const TOKEN_MARGIN_MS = 60000

function tokenClaims(token: string): { sub?: unknown; iat?: unknown; exp?: unknown } {
  try {
    return JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))) ?? {}
  } catch {
    return {}
  }
}

export function setAccessToken(token: string) {
  _accessToken = token
  const { sub, iat, exp } = tokenClaims(token)
  _tokenSubject = typeof sub === 'string' ? sub : null
  // Its length counted from now, so a phone whose clock is wrong still gets it right.
  _tokenEndsAt = typeof iat === 'number' && typeof exp === 'number' ? Date.now() + (exp - iat) * 1000 : null
}

/** The signed-in account's id, for work that must not carry on under another one. */
export function getTokenSubject(): string | null {
  return _tokenSubject
}

export function getAccessToken(): string | null {
  return _accessToken
}

/** A profile picture you uploaded and keep (row 94). */
export type KeptAvatar = { id: string; created_at: string; in_use: boolean }

export class ApiError extends Error {
  status: number
  code?: string
  details?: Record<string, unknown>
  /** Seconds the server asked us to wait (Retry-After), when it said. */
  retryAfter?: number
  constructor(
    status: number,
    message: string,
    code?: string,
    details?: Record<string, unknown>,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
  }
}

/**
 * Turn a non-2xx response into an ApiError.
 *
 * The API uses two error bodies:
 *   - `{ error: { code, message, details? } }` for plain errors. The machine-readable
 *     reason (e.g. "email_taken") is in `message`; `code` is the generic "http_error".
 *   - `{ detail: { code, details } }` for structured errors such as "tier_limit".
 * The reason ends up in both `ApiError.message` and `ApiError.code`.
 */
export async function parseApiError(res: { status: number; json: () => Promise<unknown> }): Promise<ApiError> {
  const fallback = `HTTP ${res.status}`
  let body: unknown
  try {
    body = await res.json()
  } catch {
    return new ApiError(res.status, fallback)
  }
  const isRecord = (v: unknown): v is Record<string, unknown> =>
    typeof v === 'object' && v !== null && !Array.isArray(v)
  if (!isRecord(body)) return new ApiError(res.status, fallback)

  const { detail, error } = body
  if (isRecord(detail)) {
    const code = typeof detail.code === 'string' ? detail.code : undefined
    const details = isRecord(detail.details) ? detail.details : undefined
    return new ApiError(res.status, code ?? JSON.stringify(detail), code, details)
  }
  if (typeof detail === 'string') return new ApiError(res.status, detail, detail)
  if (isRecord(error)) {
    const message = typeof error.message === 'string' && error.message ? error.message : fallback
    const rawCode = typeof error.code === 'string' ? error.code : undefined
    const code = rawCode === 'http_error' ? message : rawCode
    const details = isRecord(error.details) ? error.details : undefined
    return new ApiError(res.status, message, code, details)
  }
  return new ApiError(res.status, fallback)
}

/** Retry-After as seconds: the header is a number of seconds or a date. */
export function parseRetryAfter(value: string | null): number | undefined {
  if (!value) return undefined
  const seconds = /^\d+$/.test(value.trim()) ? Number(value) : (Date.parse(value) - Date.now()) / 1000
  return Number.isFinite(seconds) ? Math.max(0, seconds) : undefined
}

/** "refused" is the server saying nobody is signed in; "unreachable" is not having been able to ask. */
export type RefreshResult = 'ok' | 'refused' | 'unreachable'

let inflightRefresh: Promise<RefreshResult> | null = null

/**
 * Refresh the access token via the refresh cookie. "ok" when a new token was stored.
 * Single-flight: refresh tokens rotate, so concurrent callers must share one request.
 */
export function refreshAccessToken(): Promise<RefreshResult> {
  if (inflightRefresh) return inflightRefresh
  inflightRefresh = (async () => {
    let result: RefreshResult = 'unreachable'
    try {
      const res = await fetch(`${API_BASE}/v1/auth/refresh`, { method: 'POST', credentials: 'include' })
      if (res.ok) {
        const token = ((await res.json()) as Partial<TokenPair>).access_token
        if (typeof token === 'string' && token) {
          setAccessToken(token)
          return 'ok'
        }
      }
      if (res.status === 401 || res.status === 403) result = 'refused'
    } catch {}
    _accessToken = null
    return result
  })().finally(() => {
    inflightRefresh = null
  })
  return inflightRefresh
}

let _pendingDeletionHandler: (() => void) | null = null

/** Register what to do when the API says the account is pending deletion (403). */
export function setPendingDeletionHandler(fn: (() => void) | null): void {
  _pendingDeletionHandler = fn
}

function signalIfPendingDeletion(err: ApiError): ApiError {
  if (err.status === 403 && err.code === 'account_pending_deletion') _pendingDeletionHandler?.()
  return err
}

/** Row 133: what accepting now covers, and a sentence for each change since they last did. */
export type AgreementAsked = { version: number; changes: string[] }

let _agreementHandler: ((asked: AgreementAsked) => Promise<boolean>) | null = null

/** Register who asks the person to agree when the API refuses until they do (403). Its
 * answer is true once they have, or false when they were not asked or left instead. */
export function setAgreementHandler(fn: ((asked: AgreementAsked) => Promise<boolean>) | null): void {
  _agreementHandler = fn
}

const mustAgreeFirst = (err: ApiError) => err.status === 403 && err.code === 'agreement_required'

// A page that polls keeps asking while the agreement is on screen: one waiting read per
// address, so agreeing hours later doesn't send them all at once.
const _heldReads = new Map<string, Promise<unknown>>()

/**
 * The API refused, before doing anything, because the terms changed. The request waits while
 * the person is asked, then goes again: a save started before the question still saves, and
 * the page never learns of it. *read*: the address, for a read.
 */
function afterAgreeing<T>(err: ApiError, read: string | null, again: () => Promise<T>): Promise<T> {
  const version = typeof err.details?.version === 'number' ? err.details.version : 1
  const changes = Array.isArray(err.details?.changes) ? err.details.changes.map(String) : []
  const asked = _agreementHandler ? _agreementHandler({ version, changes }) : Promise.resolve(false)
  const later = asked.then((agreed) => {
    if (read !== null) _heldReads.delete(read)
    if (!agreed) throw err
    return again()
  })
  if (read !== null) _heldReads.set(read, later)
  return later
}

/** How long a picture may take, sign-in refresh included. A thumbnail that hangs keeps others waiting (thumbTurns). */
export const PICTURE_LIMIT_MS = { small: 30_000, big: 120_000, original: 600_000 }

async function apiFetchBlob(path: string, limitMs = PICTURE_LIMIT_MS.small): Promise<Blob> {
  const held = _heldReads.get(path)
  if (held) return held as Promise<Blob>
  try {
    return await fetchBlobInTime(path, limitMs)
  } catch (err) {
    // Out here, so the time limit doesn't run while the person reads what they agree to.
    if (err instanceof ApiError && mustAgreeFirst(err)) return afterAgreeing(err, path, () => apiFetchBlob(path, limitMs))
    throw err
  }
}

function fetchBlobInTime(path: string, limitMs: number): Promise<Blob> {
  return new Promise((resolve, reject) => {
    const abort = new AbortController()
    const timer = setTimeout(() => {
      abort.abort()
      reject(new DOMException('The picture took too long.', 'TimeoutError'))
    }, limitMs)
    fetchBlob(path, abort.signal).then(resolve, reject).finally(() => clearTimeout(timer))
  })
}

async function fetchBlob(path: string, signal: AbortSignal, retryOn401 = true): Promise<Blob> {
  const headers: HeadersInit = {}
  if (_accessToken) {
    (headers as Record<string, string>)['Authorization'] = `Bearer ${_accessToken}`
  }
  const res = await fetch(`${API_BASE}${path}`, {
    headers,
    credentials: 'include',
    signal,
  })
  if (res.status === 401 && retryOn401) {
    const refreshed = await refreshAccessToken()
    if (refreshed === 'ok') return fetchBlob(path, signal, false)
    if (refreshed === 'unreachable') throw new TypeError('Failed to fetch')
    throw new ApiError(401, 'unauthorized')
  }
  if (!res.ok) throw signalIfPendingDeletion(await parseApiError(res))
  return res.blob()
}

async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
  retryOn401 = true,
): Promise<T> {
  const read = (options.method ?? 'GET') === 'GET' ? path : null
  const held = read !== null && _heldReads.get(read)
  if (held) return held as Promise<T>

  const headers: HeadersInit = {
    'Content-Type': 'application/json',
    ...options.headers,
  }

  if (_accessToken) {
    ;(headers as Record<string, string>)['Authorization'] = `Bearer ${_accessToken}`
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    credentials: 'include',
  })

  if (res.status === 401 && retryOn401) {
    const err = await parseApiError(res)
    // The account is gone or blocked (row 54): a refresh can't fix that, and
    // retrying would hide the reason the screen needs to show.
    if (err.code === 'account_unavailable') {
      _accessToken = null
      throw err
    }
    const refreshed = await refreshAccessToken()
    if (refreshed === 'ok') return apiFetch<T>(path, options, false)
    if (refreshed === 'unreachable') throw new TypeError('Failed to fetch')
    throw new Error('unauthorized')
  }

  if (!res.ok) {
    const err = signalIfPendingDeletion(await parseApiError(res))
    if (mustAgreeFirst(err)) return afterAgreeing(err, read, () => apiFetch<T>(path, options))
    throw err
  }

  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type TemperatureUnit = 'F' | 'C'

export type AvatarIconName =
  | 'cat'
  | 'dog'
  | 'bird'
  | 'fish'
  | 'rabbit'
  | 'squirrel'
  | 'turtle'
  | 'panda'
  | 'snail'
  | 'flower'
  | 'sun'
  | 'moon'
  | 'rocket'
  | 'rainbow'
  | 'cake'
  | 'paw-print'

export type AvatarChoice =
  | { kind: 'photo' }
  | { kind: 'icon'; name: AvatarIconName }
  | { kind: 'initial' }

export interface UserProfile {
  id: string
  email: string
  display_name: string | null
  subscription_tier: string
  is_admin: boolean
  email_verified_at: string | null
  // Row 127: false only for a password account that has not opened its confirm link.
  email_verified: boolean
  temperature_unit: TemperatureUnit
  theme: Theme
  avatar: AvatarChoice
  deletion_scheduled_for: string | null
  // Row 112: when the account agreed to the AI; null until it has.
  ai_agreed_at: string | null
  // Row 133: whether they must agree (again) before going on, what agreeing now accepts,
  // and what changed since they last did. Missing only from a server older than this page.
  agreement_needed?: boolean
  agreement_version?: number
  agreement_changes?: string[]
  // Row 122: whether the bell and the Diaries page tell you about each.
  notify_comments: boolean
  notify_reactions: boolean
  // Row 128: whether the bell tells you about new drafts.
  notify_diary: boolean
  // Row 127: the weekly round-up email, and the zone its Saturday 09:00 is read in.
  notify_roundup: boolean
  /** Row 169: the email before an entry shares itself. */
  notify_self_share?: boolean
  time_zone: string | null
  // Row 158: GIFs in comments load by themselves. Missing from a server older than this page.
  show_gifs?: boolean
  // R23: unconfirmed, and a confirm link is out (unused, unexpired). Accounts from
  // before row 127 were never sent one.
  confirm_pending: boolean
  // Row 67: the night ("2026-12-22") Perfect Day was restored from, for two weeks after.
  restored_from?: string | null
}

/** `deleted`: the small picture of one in Recently deleted. */
export type PhotoKind = 'full' | 'thumb' | 'screen' | 'deleted'

/** Of the entries you can open: how many a photo is on, and whether one is "Just for us". */
export interface LibraryPhoto extends Photo {
  entries: number
  just_us: boolean
  /** On no entry at all, also none that you can't open. */
  loose: boolean
  /** By you; then `own_taken_at` is what the photo itself says. */
  date_changed: boolean
  own_taken_at: string | null
}

/** An entry that one of your photos is on. */
export interface PhotoEntry {
  id: string
  title: string | null
  entry_date: string
  entry_end_date: string | null
  /** null: you are only tagged in it. */
  diary_name: string | null
}

export interface DeletedPhoto extends Photo {
  erases_at: string
}

export interface RestoredPhotos {
  restored: number
  /** Uploaded again since: the copy in the library stays the one. */
  already_there: number
  gone: number
  /** Restored, but not back on an entry they were on. */
  left_off: number
}

export interface PhotoPlaces {
  entries: {
    id: string
    title: string | null
    entry_date: string
    entry_end_date: string | null
    diary_id: string
    diary_name: string
    /** How many more photos it takes; null: no limit. */
    room: number | null
  }[]
  /** Where a new entry can be made. */
  diaries: { id: string; name: string }[]
}

/** On an entry, someone with view-only access is sent only the id (services/viewer_entry.py). */
export type Photo = {
  id: string
  mime_type: string | null
  bytes: number | null
  taken_at: string | null
  lat: number | null
  lon: number | null
  source: string
  finalized_at: string | null
  created_at: string
  deleted_at: string | null
  has_thumbnail: boolean
}

/** POST /v1/photos. The field is missing from an API of before 2026-12-27. */
export type UploadedPhoto = Photo & {
  /** The person had this very photo, so this is the photo they have; nothing was stored. */
  already_in_library?: boolean
}

/** POST /v1/entries/{id}/photos. The field is missing from an API of before 2026-12-27. */
export type AttachedPhoto = Photo & {
  /** It was on the entry before this request. */
  already_on_entry?: boolean
}

/** The diary owner's plan, on GET /v1/diaries/{id} and GET /v1/entries/{id}. null = unlimited. */
export interface OwnerPlan {
  tier: string
  plan_name: string
  ai_drafts_limit: number | null
  ai_drafts_left: number | null
  /** YYYY-MM-DD */
  resets_on: string
  photos_per_entry: number | null
  read_only: boolean
  /** Backfill is on this plan */
  backfill: boolean
  /** Furthest back a scan may look, in days; null = no limit */
  scan_past_days_max: number | null
}

/** The caller's own plan and usage, from GET /v1/auth/me/plan. null = unlimited. */
export interface MyPlan {
  tier: string
  plan_name: string
  diaries_limit: number
  diaries_used: number
  ai_drafts_limit: number | null
  ai_drafts_used: number
  ai_drafts_left: number | null
  resets_on: string
  photos_per_entry: number | null
  read_only_diary_ids: string[]
  backfill: boolean
  scan_past_days_max: number | null
  /** People allowed per shared diary; null = unlimited */
  people_per_diary: number | null
  /** Whether the plan allows editors */
  editors: boolean
  storage: PhotoStorage
  /** Whether the owner sees how recently each person looked at a diary */
  last_looked: boolean
}

/** Whether there is room for more photos: all an editor learns about the diary's owner. */
export interface PhotoStorageRoom {
  /** From 90%. */
  near_full: boolean
  full: boolean
}

/** What the caller's photos take up, and what their plan has room for. */
export interface PhotoStorage extends PhotoStorageRoom {
  used_bytes: number
  limit_bytes: number
  photos: number
}

/** GET /v1/plans: what the plans page shows from the API's own limits. */
export interface PublicPlan {
  tier: string
  plan_name: string
  storage_bytes: number
}

export type DiaryRole = 'owner' | 'editor' | 'viewer'

/** A "Send photos" link from an entry (tracker row 72). */
export interface PhotoShare {
  id: string
  /** Only while it can still be opened. */
  url_token: string | null
  photo_count: number
  expires_at: string
  /** "sent": to a friend by name (row 147), so there was never a link. */
  state: 'open' | 'opened' | 'sent' | 'off' | 'expired'
  /** The display name of whoever opened it, or the friend it was sent to; never an email address. */
  opened_by_name: string | null
  opened_at: string | null
}

/** A photo in the signed-in person's Shared-with-you box: their own copy. */
export interface ReceivedPhoto {
  id: string
  status: 'processing' | 'ready' | 'failed'
  from_name: string
  received_at: string
  /** The picture, through api.photos.get; null while it is being made. */
  photo_id: string | null
  taken_at: string | null
}

/** One file of "Download my data" (row 159). The API reads the days; the page only sends them back. */
export interface ExportPart {
  kind: 'data' | 'diary' | 'photos'
  diary_id?: string | null
  first?: string | null
  until?: string | null
}
export interface ExportFile {
  name: string
  bytes: number | null // of its photos; null: the data
  part: ExportPart
}
export interface ExportOverview {
  deletes_on: string | null
  sign_in_with: 'password' | 'google'
  diaries: { id: string; name: string; entries: number; photos: number; files: ExportFile[] }[]
  other: { photos: number; files: ExportFile[] }
}
export interface ExportChoices {
  diary_ids: string[]
  other_photos: boolean
  account: boolean
  drafts: boolean
  as_json: boolean
  as_csv: boolean
}

/** Members plus pending invitations; limit null = unlimited. Owner only. */
export interface PeopleCount {
  used: number
  limit: number | null
}

/** The owner is deleting their account (members only). */
export interface DeletionNotice {
  owner_name: string
  deletes_on: string
  becomes_yours: boolean
  /** Who the owner chose to receive the diary, if anyone. */
  goes_to_name?: string | null
}

export interface Invitation {
  id: string
  invited_email: string
  role: string
  expires_at: string
  status: 'pending' | 'expired'
  /** Only in the create and new-link responses */
  token: string | null
}

export type LastLooked = 'today' | 'this_week' | 'this_month' | 'before_this_month' | 'not_yet'

export interface Member {
  user_id: string
  name: string
  /** Null for a friend you picked by name: their address isn't yours to see. */
  email: string | null
  role: string
  effective_role: string
  /** null: not on the owner's plan, or in the diary since before looks were counted */
  last_looked: LastLooked | null
}

/** Someone you can pick by name (row 147). */
export interface Friend extends Person {
  /** False: `name` is "Someone", so nobody can tell who they would pick. */
  has_name: boolean
  /** The diaries you share. `yours`: they are in yours; otherwise you are in theirs. */
  diaries: { id: string; name: string; yours: boolean }[]
  /** How many entries they are tagged in close when you remove them (row 148). */
  tagged_entries?: number
  /** Titles of the wish lists and invitations you sent them by name that open now, by their link. */
  sent_pages?: string[]
}

/** A link that makes you and the one person who accepts it friends. */
export interface FriendLink {
  id: string
  token: string
  expires_at: string
}

export interface FriendLinkLook {
  person: Person
  state: 'open' | 'own' | 'friends'
  /** Their profile picture as a data: address, when they have one. */
  picture: string | null
}

export interface InvitePreview {
  diary_id: string
  diary_name: string
  owner_name: string
  role: string
  status: 'pending' | 'member' | 'owner'
}

export interface HandoverOption {
  diary_id: string
  diary_name: string
  members: { user_id: string; name: string }[]
}

/** The link to send someone: where they accept an invitation. */
export function inviteUrl(token: string): string {
  return `${window.location.origin}/invite/${token}`
}

/**
 * As the owner and editors get it. A viewer is sent only `id`, `name`, `role`, `owner_name`,
 * `owner`, `new_entries`, `new_photos` and `deletion_notice` (app/services/viewer_diary.py in the
 * API): on a page a viewer can open, check `role` before reading anything else.
 */
export interface Diary {
  id: string
  name: string
  slug: string
  timezone: string
  subject_name: string | null
  subject_relation: string
  /** The child's, "2023-03-14". */
  birth_date?: string | null
  voice_override: string | null
  tone_hint: string
  scan_enabled: boolean
  scan_interval_minutes: number
  lat: number | null
  lon: number | null
  /** The home place's name, from the city search (item 24). */
  location_name: string | null
  deleted_at: string | null
  hard_delete_after: string | null
  created_at: string
  /** The owner's plan; only on the single-diary GET */
  plan?: OwnerPlan | null
  /** The caller's effective role */
  role: DiaryRole
  owner_name: string
  /** Members only: whose diary it is, with their picture (row 121) */
  owner?: Person | null
  /** Members only: published since they last looked, 7 days at most */
  new_entries?: number | null
  /** Members only: added since they last looked to entries they had seen, 7 days at most */
  new_photos?: number | null
  /** Owner only */
  people?: PeopleCount | null
  /** Members only */
  deletion_notice?: DeletionNotice | null
  /** Owner and editors only; null when no photo from a guest is waiting. */
  guest_photos?: GuestPhotosWaiting | null
  /** Owner only (row 122): by others, on entries you haven't opened since (row 155). */
  new_comments?: number | null
  new_reactions?: number | null
}

/** Someone as the other people in a diary see them. */
export interface Person {
  id: string
  name: string
  avatar: AvatarChoice
}

export type ReactionKind = 'like' | 'love' | 'laugh' | 'cry' | 'yay'

export interface Reaction {
  kind: ReactionKind
  name: string
  mine: boolean
}

export interface TalkComment {
  id: string
  author: Person
  /** Empty when there is only a GIF. */
  body: string
  /** A GIF's short name at KLIPY (row 149). */
  gif_slug: string | null
  /** Names in it that were picked with @, as they were written (row 151). */
  mentions: string[]
  created_at: string
  /** Your own, or you own the diary. */
  can_delete: boolean
  /** The comment it answers (row 166). */
  reply_to?: string | null
  reactions?: Reaction[]
}

/** Somebody to pick with @ in a comment (row 151). */
export interface Mentionable {
  id: string
  name: string
  /** Picking them tags them in the entry, which opens it to them. */
  opens: boolean
}

/** An entry's reactions and comments (row 122). */
/** Who can see an entry (row 152), for those who can edit it. */
export interface WhoCanSeeList {
  status: EntryStatus
  owner: Person
  /** Who can open it now, you included; null unless it is published. */
  people: number | null
  /** The owner only; an editor gets `others`, a number. */
  members: { person: Person; can_edit: boolean }[] | null
  /** In the diary, besides its owner and you. */
  others: number
  invited: number
  /** Tagged, and not in the diary: they see this one entry. */
  outside: { person: Person; tagged_by: string | null; by_you: boolean; can_see_now: boolean }[]
  /** Photos that left it. With a share_id: a link nobody has opened, which can be turned off. */
  sent: { name: string | null; photos: number; share_id: string | null }[]
}

/** Somebody from outside a diary who is tagged in it (row 152), for its owner. */
export interface Outsider {
  person: Person
  entries: { entry_id: string; title: string | null; entry_date: string; can_see_now: boolean }[]
}

export interface Talk {
  /** Null for a friend tagged in the entry who isn't in its diary (row 148). */
  diary_name: string | null
  /** Names of people tagged who aren't in the diary, the caller left out: they see the comments too. */
  guests?: string[]
  reactions: Reaction[]
  /** Oldest first. */
  /** In the order written. The replies of each of them are all there. */
  comments: TalkComment[]
  has_earlier: boolean
  /** Send back to `talk.get` for the ones before these. */
  earlier?: string | null
  /** What the browser shows KLIPY; null: no GIFs (row 149). */
  gif_key: string | null
  /** You may change who is tagged in the entry. */
  can_tag?: boolean
  /** Only for the diary's owner: send back to `talk.seen` (row 155). */
  as_of?: string | null
}

/** An entry of your own diary with comments or reactions you haven't seen (row 155). */
export interface NewTalkEntry {
  entry_id: string
  title: string | null
  entry_date: string
  entry_end_date: string | null
  comments: number
  reactions: number
}

export interface NewTalk {
  /** Send back to `talk.allSeen`: anything said later stays new. Null when nothing is new. */
  as_of: string | null
  /** The newest thing said comes first. */
  entries: NewTalkEntry[]
}

export interface TalkCounts {
  reactions: number
  comments: number
}

/** One card in the Feed. */
export interface FeedEntry {
  id: string
  /** Null, like the name, when `tagged`. */
  diary_id: string | null
  diary_name: string | null
  owner: Person
  entry_date: string
  entry_end_date: string | null
  /** How old the child was: "3 years, 2 months" */
  child_age?: string | null
  title: string | null
  body_markdown: string | null
  photo_ids: string[]
  published_at: string
  /** Only for its owner and editors; never true for someone who only views the diary. */
  just_us: boolean
  /** You have it because you are tagged in it, and aren't in the diary (row 148). */
  tagged?: boolean
  /** Who is tagged, as everyone who can read the entry sees. */
  tagged_names?: string[]
  reactions: Reaction[]
  comment_count: number
}

export interface FeedPage {
  entries: FeedEntry[]
  next_cursor: string | null
  /** Send back to `feed.seen`: anything published later stays new. */
  as_of: string
  /** On the first page only. */
  new_entry_ids: string[] | null
  /** Entry id to how many photos were added since the person saw it. First page only. */
  new_photo_counts?: Record<string, number> | null
  has_shared_diaries: boolean
}

/** One row of the "On this day" card (P-1). */
export interface Memory {
  id: string
  diary_id: string
  diary_name: string
  entry_date: string
  entry_end_date: string | null
  title: string | null
  photo_id: string | null
  /** 0 when `kind` is `month`. */
  years_ago: number
}

export interface OnThisDay {
  /** `month`: a month ago today, for a diary with nothing a year old. */
  kind: 'years' | 'month'
  memories: Memory[]
}

/** A special day a diary has no entry for (row 140), on the card on its page. */
export interface SpecialDay {
  day: string
  name: string
  date: string
  /** The child's own day: chosen in this diary's settings, a holiday in Profile. */
  childs: boolean
  /** The next one is a month away, not a year. */
  monthly: boolean
}

/** Profile → Special days: the whole list, with your own choices. */
export interface SpecialDayList {
  groups: SpecialDayGroup[]
  /** Those with a child's birthday to choose about, in each one's settings. */
  diaries: { id: string; name: string }[]
}

export interface SpecialDayGroup {
  name: string
  days: { day: string; name: string; next_date: string | null; on: boolean }[]
}

/** One line of the bell (row 122), and what the diary itself has for you (row 128). */
export interface Notice {
  kind: 'comment' | 'also_commented' | 'replied' | 'reply' | 'also_replied' | 'mentioned' | 'reactions' | 'comment_reactions' | 'drafts' | 'special_day' | 'self_share' | 'self_shared' | 'friend' | 'diary_shared' | 'tagged' | 'tagged_friend' | 'photos' | 'photos_sent' | 'photos_deleted' | 'wish_list' | 'party'
  /** Null when the line is about the diary, not one entry. */
  entry_id: string | null
  entry_title: string | null
  /** The comment or reply it is about (row 166). */
  comment_id?: string | null
  /** Null for a special day that more than one of your diaries has no entry for, and for an
   *  entry whose diary you aren't in. */
  diary_id: string | null
  diary_name: string | null
  /** How many drafts are new to you, for "drafts". */
  drafts: number
  /** For "special_day". `is_today`: the line stays for the days after. */
  special_day?: { name: string; childs: boolean; date: string; is_today: boolean } | null
  /** For "self_share"; and with how many, for that and "self_shared" (row 169). */
  shares_at?: string | null
  people?: number
  /** How many, for "photos", "photos_sent" and "photos_deleted". */
  photos?: number
  /** On how many of your entries they were, for "photos_deleted". */
  entries?: number
  /** For "photos_deleted": restored, they come back to the entries too. */
  can_come_back?: boolean
  /** The page a friend sent you, for "wish_list" and "party". */
  page_title?: string | null
  page_path?: string | null
  /** Newest first. For "tagged_friend" and "photos_sent": who did it, then for whom. */
  names: string[]
  reactions: ReactionKind[]
  at: string
  is_new: boolean
}

export interface FeedSummary {
  /** Entries with something new: just published, or with new photos. */
  new_entries: number
  /** How many of those have only new photos. */
  new_photo_entries?: number
  /** The number on the bell. */
  new_notices: number
  /** The number on the photo inbox: photos ready to file. */
  waiting_photos: number
  /** Where signing in lands. */
  home: '/feed' | '/diaries'
  own_diaries: { id: string; name: string }[]
}

export interface GuestPhotosWaiting {
  waiting: number
  /** YYYY-MM-DD: when the oldest waiting photo is deleted. */
  first_delete_after: string
}

/** One "Ask for photos" link. */
export interface PhotoRequest {
  id: string
  /** YYYY-MM-DD */
  day: string
  expires_at: string
  link: { token: string; path: string }
}

/** A photo a guest sent, waiting for the parent. */
export interface GuestPhoto {
  id: string
  sender_name: string
  source_kind: 'party' | 'photo_request'
  /** The invitation's title; null once the invitation is deleted. */
  source_title: string | null
  source_day: string | null
  taken_at: string | null
  suggested_date: string
  created_at: string
  delete_after: string
}

export interface InboxGuestPhoto extends GuestPhoto {
  kind: 'guest'
  diary_id: string
}

export interface InboxSentPhoto extends ReceivedPhoto {
  kind: 'sent'
}

export interface InboxDiary {
  id: string
  name: string
  read_only: boolean
  plan_name: string
}

/** Photos someone gave this person, waiting to be filed (row 126). */
export interface PhotoInbox {
  /** Newest first. */
  photos: (InboxGuestPhoto | InboxSentPhoto)[]
  /** Guests' photos still being prepared. */
  processing: number
  /** Those of the guests' photos, and the one asked for. */
  diaries: InboxDiary[]
}

/** A place from the city search (POST /v1/geocode). */
export interface GeocodeResult {
  name: string
  admin1: string | null
  country: string | null
  lat: number
  lon: number
  timezone: string | null
  /** "Mukilteo, Washington, United States" */
  label: string
}

/** Where an entry happened. Coordinates are null unless you own the diary. */
export interface EntryLocation {
  /** null for a photo's GPS until the town list is loaded (row 89) */
  name: string | null
  lat: number | null
  lon: number | null
  /** null for a viewer when it is neither of 'photo' and 'home' */
  source: 'parent' | 'photo' | 'event' | 'home' | null
  /** A photo place whose nearest town is more than 25 km away (row 89). */
  far?: boolean
}

export interface Integration {
  provider: string
  scopes_granted: string[]
  revoked: boolean
  expires_at: string | null
  google_email: string | null
  google_name: string | null
  photos: boolean
}

export type PhotoImportStatus =
  | 'waiting' | 'copying' | 'done' | 'failed' | 'cancelled' | 'expired' | 'needs_reconnect'

export interface PhotoImport {
  id: string
  /** null: picked on the Photos page, into the library only (row 110). */
  entry_id: string | null
  status: PhotoImportStatus
  added_count: number
  /** Picks that were already on the entry (row 113); 0 for a library import. */
  already_there: number
  skipped_videos: number
  failed_names: string[]
  /** Picks the plan's photo limit left out (row 116); 0 for a library import. */
  over_limit: number
  /** Picks left out because the photo storage is full. */
  over_storage: number
}

export interface EventItem {
  id: string
  source: string
  occurred_at: string | null
  summary: string
  description: string | null
  location: string | null
  start: Record<string, string>
  end: Record<string, string>
  attendees: Array<{ displayName: string; email: string; organizer: boolean; responseStatus: string }>
  status: string
}

export interface CalendarEventSummary {
  id: string
  summary: string
  description: string
  location: string
  occurred_at: string | null
  start: Record<string, string>
  end: Record<string, string>
  attendees: Array<{ displayName?: string; email?: string; organizer?: boolean; responseStatus?: string }>
  status: string
  private: boolean // marked private in Google: makes no entry unless it is picked
}

export interface LLMGenerationSummary {
  id: string
  status: 'success' | 'failed'
  error: string | null
  created_at: string
  mode: 'events' | 'polish' | 'hybrid' | 'none'
  model: string | null
}

export interface Enrichment {
  id: string
  kind: string
  source: string | null
  payload: Record<string, unknown>
  captured_for_at: string | null
  fetched_at: string
}

/** The AI's pending version of an entry that already has text (follow-up 25.3). */
export interface Suggestion {
  title: string | null
  body_markdown: string
  flagged_tokens: string[]
  body_source: 'llm' | 'llm_polished' | 'llm_hybrid'
  created_at: string
}

/** Why an entry's AI draft is not ready yet: waiting in the queue, or being written. */
export type AiStatus = 'queued' | 'writing'

/** just_us: only the diary's owner and editors see it; the API gives it to nobody else. */
export type EntryStatus = 'draft' | 'published' | 'just_us'

/** Who a published entry is for: everyone in the diary, or its owner and editors. */
export type Audience = 'everyone' | 'us'

/** Why a draft of an automatic rule isn't going out by itself. */
export type WaitingReason =
  | 'kept' | 'older' | 'read_only' | 'private' | 'event_gone' | 'nobody' | 'before_people'
  | 'tagged' | 'writing' | 'no_story' | 'words' | 'suggestion' | 'no_photo'

/** Whether a draft will share itself (row 169). "off": no rule shares it automatically. */
export interface SelfShare {
  state: 'off' | 'waiting' | 'scheduled'
  reason: WaitingReason | null
  /** Null while scheduled: known within minutes. */
  shares_at: string | null
  people: number
}

/** A draft that is about to share itself. */
export interface RunningShare {
  entry_id: string
  title: string | null
  diary_id: string
  diary_name: string
  shares_at: string | null
  people: number
}

export interface Entry {
  id: string
  diary_id: string
  entry_date: string
  entry_end_date: string | null
  /** How old the child was: "3 years, 2 months" */
  child_age?: string | null
  title: string | null
  body_markdown: string | null
  body_source: 'llm' | 'fallback' | 'llm_polished' | 'llm_hybrid' | 'user'
  flagged_tokens: string[] | null
  status: EntryStatus
  /** The owner's unit for showing this entry's temperature */
  temperature_unit?: TemperatureUnit | null
  created_by: 'auto' | 'manual'
  creation_source: 'manual' | 'calendar_pick' | 'rule' | 'legacy_auto'
  published_at: string | null
  deleted_at: string | null
  /** When an entry in the trash is erased for good; only in the trash list */
  erases_at?: string | null
  created_at: string
  updated_at: string
  events: EventItem[]
  rule_matches: RuleMatchSummary[]
  last_generation: LLMGenerationSummary | null
  photos: Photo[]
  enrichments: Enrichment[]
  suggestion: Suggestion | null
  /** Set while an AI draft for this entry is queued or being written */
  ai_status: AiStatus | null
  location: EntryLocation | null
  /** IANA time zone for this entry's event times and date; null = the diary's */
  tz_override: string | null
  /** The caller may edit this entry (not a viewer) */
  can_edit: boolean
  /** The owner's plan; only on the single-entry GET */
  plan?: OwnerPlan | null
  /** Row 122: how many; only in a diary's list, and not for drafts. */
  talk?: TalkCounts | null
  /** Drafts only: what this copy of the draft says. Publish sends it back (see api.entries.publish). */
  review_version?: string | null
  /** Drafts: whether it will share itself. Null in the answer to a change: ask again. */
  self_share?: SelfShare | null
  /** Row 148: the friends tagged in it. */
  tags?: Person[] | null
  /** The names among them that aren't in the diary, for those who can edit. Also on waiting drafts. */
  guests?: string[] | null
  /** You have it by your tag alone: `diary_id` is empty, and `owner` says whose it is. */
  tagged?: boolean
  owner?: Person
}

/** Who will see an entry of this diary, apart from the caller. */
export interface DraftAudience {
  /** Others in the diary; for an editor this includes the owner. */
  people: number
  /** The owner only: the display names among them, never an email address. */
  names: string[]
  /** The owner only: invited and not in yet. */
  invited: number
}

/** A page of a diary's waiting drafts, oldest day first. Owner and editors only. */
export interface WaitingDrafts {
  entries: Entry[]
  next_cursor: string | null
  audience: DraftAudience
  plan: OwnerPlan
  temperature_unit: TemperatureUnit
}

/** An entry as the month view lists it: enough to show it and open it. */
export type FoundEntry = Pick<Entry, 'id' | 'title' | 'entry_date' | 'entry_end_date' | 'status'>

/** A search result: the entry and the words around the first match. */
export interface SearchHit extends FoundEntry {
  snippet: string
}

export interface EntrySearchResult {
  entries: SearchHit[]
  /** There are older ones that aren't listed */
  more: boolean
}

/** One month of a diary. Months are "2026-03"; first and last are null in an empty diary. */
export interface DiaryMonth {
  month: string
  first_month: string | null
  last_month: string | null
  /** Every month an entry starts in, oldest first */
  months: string[]
  entries: FoundEntry[]
}

/**
 * What only the owner and editors are sent about an entry (app/services/viewer_entry.py in
 * the API). A viewer's answer has none of these fields, so they are filled in as empty here
 * and the pages can read every entry the same way.
 */
const NOT_SENT_TO_VIEWERS = {
  body_source: 'user',
  creation_source: 'manual',
  created_by: 'manual',
  flagged_tokens: null,
  events: [],
  rule_matches: [],
  last_generation: null,
  suggestion: null,
  ai_status: null,
  plan: null,
} satisfies Partial<Entry>

type EntryAnswer = Omit<Entry, keyof typeof NOT_SENT_TO_VIEWERS> & Partial<Entry>

/** And what a friend tagged in the entry isn't sent either (services/tagged_entry.py): they
 *  aren't in the diary, and the entry only opens to them while it is published. */
const NOT_SENT_TO_TAGGED = {
  diary_id: '',
  status: 'published',
  deleted_at: null,
  created_at: '',
  updated_at: '',
  tz_override: null,
} satisfies Partial<Entry>

function readEntry(answer: EntryAnswer): Entry {
  return { ...NOT_SENT_TO_VIEWERS, ...(answer.tagged ? NOT_SENT_TO_TAGGED : {}), ...answer }
}

/** What PATCH /v1/entries/{id} accepts. location: null = use the automatic place. */
export type EntryPatch = Partial<Pick<Entry, 'title' | 'body_markdown' | 'entry_date' | 'entry_end_date' | 'tz_override'>> & {
  location?: { name: string; lat: number; lon: number } | null
  /** Friends picked with @, by id: saved with the rest or not at all (row 148). */
  add_tags?: string[]
}

export interface ScanConfig {
  /** Only the owner may scan: scans read the owner's calendar. */
  can_scan: boolean
  /** The diary OWNER's Google Calendar connection. 'lost': revoked or no calendar access.
   *  A viewer is sent neither this nor anything below, only `can_scan`. */
  calendar: 'connected' | 'lost' | 'none'
  scan_enabled: boolean
  scan_interval_minutes: number
  last_scan_status: string | null
  next_scan_after: string | null
  consecutive_failures: number
}

/** One of the owner's Google calendars, in the diary's settings (row 76). */
export interface CalendarChoice {
  id: string
  /** null: the main calendar, when Google's name for it can't be had */
  name: string | null
  main: boolean
  /** Someone else's calendar, shared with the owner */
  shared: boolean
  /** The diary reads it */
  selected: boolean
  /** The last scan couldn't read it. 'gone': deleted, or no longer shared with the owner */
  problem: 'gone' | 'failed' | null
}

export interface CalendarChoices {
  calendar: ScanConfig['calendar']
  /** How many a diary may read */
  max: number
  calendars: CalendarChoice[]
}

export interface ScanRun {
  id: string
  diary_id: string
  triggered_by: string
  started_at: string
  completed_at: string | null
  status: 'running' | 'success' | 'partial' | 'failed'
  events_calendar: number
  entries_created: number
  errors?: Array<{ source: string; message: string }> | null
}

export interface RuleConditionLeaf {
  field: 'title' | 'description' | 'location' | 'attendee_email'
  op: 'contains' | 'contains_word' | 'equals' | 'not_contains'
  value: string
}

export interface RuleConditionGroup {
  op: 'AND' | 'OR'
  children: RuleCondition[]
}

export type RuleCondition = RuleConditionLeaf | RuleConditionGroup

/** What happens to the entries a rule makes (row 169). */
export type RuleSharing = 'draft' | 'ask' | 'auto'

export interface RuleOptions {
  recurring?: 'per_instance' | 'per_series'
  multi_day?: 'per_day' | 'spanning'
}

export interface Rule {
  id: string
  diary_id: string
  name: string
  condition: RuleCondition
  options: RuleOptions
  enabled: boolean
  sharing: RuleSharing
  /** Who made the rule; only the server sets the auto and AI kinds. */
  source: 'user' | 'auto_name' | 'auto_learned' | 'ai'
  conditions_edited: boolean
  last_applied_at: string | null
  created_at: string
  updated_at: string
}

export interface RuleCreate {
  name: string
  condition: RuleCondition
  options?: RuleOptions
  enabled?: boolean
  sharing?: RuleSharing
  /** 'ai': an AI suggestion the owner added. Left out: the owner's own. */
  source?: 'user' | 'ai'
}

/** A rule the AI suggests. Nothing is saved until the owner adds it. */
export interface RuleSuggestion {
  /** The sentence shown, and the added rule's name. */
  name: string
  condition: RuleCondition
  /** Events of the last 90 days it would have matched. */
  matched_count: number
  /** Up to 3 of them, newest first. `date` is the diary's day, YYYY-MM-DD. */
  examples: Array<{ summary: string; date: string | null; location: string }>
}

export interface RulePreview {
  matched_count: number
  total_evaluated: number
  threshold_exceeded: boolean
  sample: Array<{ summary: string; occurred_at: string | null; location: string }>
}

export interface RuleMatchSummary {
  rule_id: string
  rule_name: string
  matched_at: string
}

export interface BackfillRun {
  id: string
  diary_id: string
  from_date: string
  to_date: string
  sources: string[]
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled'
  started_at: string | null
  completed_at: string | null
  events_ingested: number
  entries_created: number
  error: string | null
}

// ---------------------------------------------------------------------------
// API functions
// ---------------------------------------------------------------------------

/** Hard ceiling for one upload request. */
export const UPLOAD_TIMEOUT_MS = 600000
/** An upload with no progress (or no server answer) for this long is a dead connection. */
export const UPLOAD_STALL_MS = 60000

/** A person's claim on a wish-list item. Only managers get these. */
export interface WishListClaim {
  id: string
  name: string
  signed_in: boolean
  created_at: string
}

export interface WishListItem {
  id: string
  name: string
  url: string | null
  note: string | null
  many: boolean
  taken: boolean
  claim_count: number
  mine: boolean
  /** Managers only; viewers get null. */
  claims: WishListClaim[] | null
}

export interface WishListLink {
  token: string
  /** "/p/{token}": join it to the site's origin. */
  path: string
}

export interface WishListSummary {
  id: string
  diary_id: string
  title: string
  /** YYYY-MM-DD */
  list_date: string
  status: 'draft' | 'published'
  item_count: number
}

export interface WishList {
  id: string
  diary_id: string
  title: string
  list_date: string
  pasted_list_url: string | null
  status: 'draft' | 'published'
  items: WishListItem[]
  /** Managers only, while the list is published and its link is on. */
  link: WishListLink | null
  /** For those who manage it: the friends who were told by name (row 147). */
  sent_to?: Person[] | null
  /** Managers only: the owner's name as people with the link see it ("Shared by ..."). */
  shared_by?: string | null
}

export type WishListFields = { title?: string; list_date?: string; pasted_list_url?: string | null }
export type WishListItemFields = { name?: string; url?: string | null; note?: string | null; many?: boolean }

export type RsvpAnswer = 'yes' | 'no' | 'maybe'

/** A question the parent asks with the invitation. Pick questions have choices; a short answer has none. */
export interface PartyQuestion {
  id: string
  prompt: string
  kind: 'one' | 'many' | 'text'
  choices: { id: string; label: string }[]
}

/** One answer to one question: choice ids for a pick question, text for a short answer. */
export interface PollAnswer {
  question_id: string
  choice_ids: string[]
  text: string | null
}

/** One guest's answer. Managers get all of them; everyone else only their own. */
export interface Rsvp {
  id: string
  name: string
  signed_in: boolean
  answer: RsvpAnswer
  adults: number
  children: number
  food_note: string
  poll: PollAnswer[]
  updated_at: string
}

/** What a signed-in member sends; `name` is only for the public page. */
export interface RsvpIn {
  answer: RsvpAnswer
  adults: number
  children: number
  food_note: string
  /** Left out, the stored answers stay; a list replaces them all. */
  poll?: PollAnswer[]
  name?: string
}

export interface PartySummary {
  id: string
  diary_id: string
  title: string
  /** YYYY-MM-DD */
  party_date: string
  /** "HH:MM:SS" */
  start_time: string
  status: 'draft' | 'published'
  cancelled: boolean
}

export interface Party {
  id: string
  diary_id: string
  title: string
  party_date: string
  start_time: string
  end_time: string | null
  place: string | null
  /** Row 107: the street address, for Get Directions. Null on invitations made before. */
  address: string | null
  note: string | null
  rsvp_by: string | null
  no_gifts: boolean
  status: 'draft' | 'published'
  cancelled: boolean
  rsvp_open: boolean
  coming: number
  wish_list: { id: string; title: string } | null
  my_rsvp: Rsvp | null
  questions: PartyQuestion[]
  /** Managers only. */
  rsvps: Rsvp[] | null
  /** Managers only, while the invitation is published and its link is on. */
  link: WishListLink | null
  /** For those who manage it: the friends who were told by name (row 147). */
  sent_to?: Person[] | null
  /** The owner's name as people with the link see it. */
  shared_by: string | null
  /** Managers only: photos from guests waiting for review. */
  guest_photo_count?: number | null
}

export type PartyFields = {
  title?: string
  party_date?: string
  /** "HH:MM" */
  start_time?: string
  end_time?: string | null
  place?: string | null
  address?: string | null
  note?: string | null
  rsvp_by?: string | null
  wish_list_id?: string | null
  no_gifts?: boolean
}

export const api = {
  auth: {
    /** *next*: the invite signed up from, so the confirm email's link returns there (row 127). */
    async register(email: string, password: string, displayName?: string, next?: string): Promise<TokenPair> {
      return apiFetch('/v1/auth/register', {
        method: 'POST',
        // Row 112: the sign-up form can't be sent without its agreement box ticked.
        body: JSON.stringify({ email, password, display_name: displayName, ai_agreement: true, next }),
      })
    },
    /** For the sign-in page: whether a backup was restored in the last two weeks. */
    async signInNotice(): Promise<{ recently_restored: boolean }> {
      return apiFetch('/v1/auth/sign-in-notice', {}, false)
    },
    async login(email: string, password: string): Promise<TokenPair> {
      // retryOn401 = false: a 401 here means wrong credentials, not an expired session.
      return apiFetch('/v1/auth/login', {
        method: 'POST',
        body: JSON.stringify({ email, password }),
      }, false)
    },
    async logout(): Promise<void> {
      return apiFetch('/v1/auth/logout', { method: 'POST' })
    },
    async socialGoogle(idToken: string): Promise<TokenPair> {
      return apiFetch('/v1/auth/social/google', {
        method: 'POST',
        body: JSON.stringify({ id_token: idToken }),
      }, false)
    },
    async me(): Promise<UserProfile> {
      return apiFetch('/v1/auth/me')
    },
    async updateProfile(p: {
      display_name?: string
      temperature_unit?: TemperatureUnit
      theme?: Theme
      avatar_icon?: AvatarIconName | null
      notify_comments?: boolean
      notify_reactions?: boolean
      notify_diary?: boolean
      notify_roundup?: boolean
      notify_self_share?: boolean
      time_zone?: string
      show_gifs?: boolean
    }): Promise<UserProfile> {
      return apiFetch('/v1/auth/me', { method: 'PATCH', body: JSON.stringify(p) })
    },
    async uploadAvatar(file: Blob): Promise<UserProfile> {
      return apiFetch('/v1/auth/me/avatar', {
        method: 'PUT',
        body: file,
        headers: { 'Content-Type': file.type || 'application/octet-stream' },
      })
    },
    async avatar(): Promise<Blob> {
      return apiFetchBlob('/v1/auth/me/avatar')
    },
    async deleteAvatar(): Promise<UserProfile> {
      return apiFetch('/v1/auth/me/avatar', { method: 'DELETE' })
    },
    /** Row 94: the pictures you uploaded and keep (up to 5), newest first. */
    async keptAvatars(): Promise<KeptAvatar[]> {
      return apiFetch('/v1/auth/me/avatars')
    },
    async keptAvatar(id: string): Promise<Blob> {
      return apiFetchBlob(`/v1/auth/me/avatars/${encodeURIComponent(id)}`)
    },
    async useKeptAvatar(id: string): Promise<UserProfile> {
      return apiFetch(`/v1/auth/me/avatars/${encodeURIComponent(id)}/use`, { method: 'PUT' })
    },
    async deleteKeptAvatar(id: string): Promise<UserProfile> {
      return apiFetch(`/v1/auth/me/avatars/${encodeURIComponent(id)}`, { method: 'DELETE' })
    },
    async logoutAll(): Promise<void> {
      return apiFetch('/v1/auth/logout-all', { method: 'POST' })
    },
    async deleteAccount(handovers?: Record<string, string>): Promise<{
      deletion_scheduled_for: string
      handovers?: Record<string, string>
      /** Row 49: false when the address was never confirmed; they restore by signing in. */
      restore_link_emailed?: boolean
    }> {
      return apiFetch('/v1/auth/account', {
        method: 'DELETE',
        ...(handovers ? { body: JSON.stringify({ handovers }) } : {}),
      })
    },
    async handoverOptions(): Promise<HandoverOption[]> {
      return apiFetch('/v1/auth/account/handover-options')
    },
    async restoreAccount(): Promise<void> {
      return apiFetch('/v1/auth/account/restore', { method: 'POST' })
    },
    /** Row 49: undo a deletion with the emailed link; signed out, and it signs nobody in. */
    async restoreByLink(token: string): Promise<void> {
      await apiFetch('/v1/auth/account/restore-link', { method: 'POST', body: JSON.stringify({ token }) }, false)
    },
    /** Rows 112 and 133: record that the account agreed. *version*: the newest change shown. */
    async agreeToAi(version: number): Promise<UserProfile> {
      return apiFetch('/v1/auth/ai-agreement', { method: 'POST', body: JSON.stringify({ version }) })
    },
    async myPlan(): Promise<MyPlan> {
      return apiFetch('/v1/auth/me/plan')
    },
    /** Row 127: the emailed confirm link; works signed out. */
    async confirmEmail(token: string): Promise<{ email_verified: boolean }> {
      return apiFetch('/v1/auth/email/confirm', { method: 'POST', body: JSON.stringify({ token }) }, false)
    },
    /** Send the confirm link again; `next` (an /invite/ path) brings an invitee back. */
    async sendConfirmEmail(next?: string): Promise<void> {
      await apiFetch('/v1/auth/email/confirm/send', {
        method: 'POST',
        body: JSON.stringify(next ? { next } : {}),
      })
    },
    async forgotPassword(email: string): Promise<void> {
      await apiFetch('/v1/auth/password/forgot', { method: 'POST', body: JSON.stringify({ email }) }, false)
    },
    /** Sets the new password and signs this browser in, like login. */
    async resetPassword(token: string, password: string): Promise<TokenPair> {
      return apiFetch('/v1/auth/password/reset', { method: 'POST', body: JSON.stringify({ token, password }) }, false)
    },
    /** An email's unsubscribe link; no sign-in. Without *kind*, the round-up's. */
    async unsubscribeRoundup(userId: string, token: string, kind?: 'share'): Promise<void> {
      await apiFetch(
        `/v1/email/unsubscribe?u=${encodeURIComponent(userId)}&t=${encodeURIComponent(token)}${kind ? `&k=${kind}` : ''}`,
        { method: 'POST' },
        false,
      )
    },
  },

  sharing: {
    /** Row 152: who from outside is tagged in the diary. The owner only. */
    async outside(diaryId: string): Promise<Outsider[]> {
      return apiFetch(`/v1/diaries/${diaryId}/outside`)
    },
    /** Takes their tag off every entry of it. */
    async removeOutside(diaryId: string, userId: string): Promise<void> {
      return apiFetch(`/v1/diaries/${diaryId}/outside/remove`, { method: 'POST', body: JSON.stringify({ user_id: userId }) })
    },
    async invite(diaryId: string, email: string, role: string): Promise<Invitation> {
      return apiFetch(`/v1/diaries/${diaryId}/invitations`, {
        method: 'POST',
        body: JSON.stringify({ email, role }),
      })
    },
    async invitations(diaryId: string): Promise<Invitation[]> {
      return apiFetch(`/v1/diaries/${diaryId}/invitations`)
    },
    async revoke(diaryId: string, invId: string): Promise<void> {
      return apiFetch(`/v1/diaries/${diaryId}/invitations/${invId}`, { method: 'DELETE' })
    },
    async newLink(diaryId: string, invId: string): Promise<Invitation> {
      return apiFetch(`/v1/diaries/${diaryId}/invitations/${invId}/new-link`, { method: 'POST' })
    },
    async members(diaryId: string): Promise<Member[]> {
      return apiFetch(`/v1/diaries/${diaryId}/permissions`)
    },
    /** Share with a friend: they are in at once. */
    async addFriend(diaryId: string, userId: string, role: string): Promise<Member> {
      return apiFetch(`/v1/diaries/${diaryId}/members`, {
        method: 'POST',
        body: JSON.stringify({ user_id: userId, role }),
      })
    },
    async setRole(diaryId: string, userId: string, role: string): Promise<Member> {
      return apiFetch(`/v1/diaries/${diaryId}/permissions/${userId}`, {
        method: 'PATCH',
        body: JSON.stringify({ role }),
      })
    },
    async remove(diaryId: string, userId: string): Promise<void> {
      return apiFetch(`/v1/diaries/${diaryId}/permissions/${userId}`, { method: 'DELETE' })
    },
    async preview(token: string): Promise<InvitePreview> {
      return apiFetch(`/v1/invitations/${encodeURIComponent(token)}`)
    },
    async accept(token: string): Promise<{ diary_id: string }> {
      return apiFetch(`/v1/invitations/${encodeURIComponent(token)}/accept`, { method: 'POST' })
    },
    async decline(diaryId: string): Promise<void> {
      return apiFetch(`/v1/diaries/${diaryId}/handover/decline`, { method: 'POST' })
    },
  },

  wishLists: {
    async list(diaryId: string): Promise<WishListSummary[]> {
      return apiFetch(`/v1/diaries/${diaryId}/wish-lists`)
    },
    async create(diaryId: string, data: WishListFields & { title: string; list_date: string }): Promise<WishList> {
      return apiFetch(`/v1/diaries/${diaryId}/wish-lists`, { method: 'POST', body: JSON.stringify(data) })
    },
    async get(id: string): Promise<WishList> {
      return apiFetch(`/v1/wish-lists/${id}`)
    },
    async update(id: string, data: WishListFields): Promise<WishList> {
      return apiFetch(`/v1/wish-lists/${id}`, { method: 'PATCH', body: JSON.stringify(data) })
    },
    async remove(id: string): Promise<void> {
      return apiFetch(`/v1/wish-lists/${id}`, { method: 'DELETE' })
    },
    async addItem(id: string, data: WishListItemFields & { name: string }): Promise<WishListItem> {
      return apiFetch(`/v1/wish-lists/${id}/items`, { method: 'POST', body: JSON.stringify(data) })
    },
    async updateItem(itemId: string, data: WishListItemFields): Promise<WishListItem> {
      return apiFetch(`/v1/wish-list-items/${itemId}`, { method: 'PATCH', body: JSON.stringify(data) })
    },
    async removeItem(itemId: string): Promise<void> {
      return apiFetch(`/v1/wish-list-items/${itemId}`, { method: 'DELETE' })
    },
    async publish(id: string): Promise<WishList> {
      return apiFetch(`/v1/wish-lists/${id}/publish`, { method: 'POST' })
    },
    async unpublish(id: string): Promise<WishList> {
      return apiFetch(`/v1/wish-lists/${id}/unpublish`, { method: 'POST' })
    },
    async linkOff(id: string): Promise<WishList> {
      return apiFetch(`/v1/wish-lists/${id}/link/off`, { method: 'POST' })
    },
    async newLink(id: string): Promise<WishList> {
      return apiFetch(`/v1/wish-lists/${id}/link/new`, { method: 'POST' })
    },
    /** Tells a friend: their bell opens the list's page. */
    async send(id: string, friendId: string): Promise<WishList> {
      return apiFetch(`/v1/wish-lists/${id}/send`, { method: 'POST', body: JSON.stringify({ user_id: friendId }) })
    },
    async claim(itemId: string): Promise<WishListItem> {
      return apiFetch(`/v1/wish-list-items/${itemId}/claim`, { method: 'POST' })
    },
    async unclaim(itemId: string): Promise<WishListItem> {
      return apiFetch(`/v1/wish-list-items/${itemId}/claim`, { method: 'DELETE' })
    },
    /** A manager removes someone else's claim. */
    async release(claimId: string): Promise<void> {
      return apiFetch(`/v1/wish-list-claims/${claimId}`, { method: 'DELETE' })
    },
    async comingUp(diaryId: string): Promise<{ wish_lists: WishListSummary[]; parties: PartySummary[] }> {
      return apiFetch(`/v1/diaries/${diaryId}/coming-up`)
    },
  },

  photoRequests: {
    async list(diaryId: string): Promise<PhotoRequest[]> {
      return apiFetch(`/v1/diaries/${diaryId}/photo-requests`)
    },
    async create(diaryId: string, day: string): Promise<PhotoRequest> {
      return apiFetch(`/v1/diaries/${diaryId}/photo-requests`, { method: 'POST', body: JSON.stringify({ day }) })
    },
    async remove(id: string): Promise<void> {
      return apiFetch(`/v1/photo-requests/${id}`, { method: 'DELETE' })
    },
  },

  friends: {
    async list(): Promise<{ friends: Friend[]; links: FriendLink[] }> {
      return apiFetch('/v1/friends')
    },
    /** They lose the diaries you shared with them, unless `keepAccess`. `newLinks`: the pages you
     *  sent them get new links, so the ones they have stop working. */
    async remove(userId: string, keepAccess: boolean, newLinks: boolean): Promise<void> {
      return apiFetch('/v1/friends/remove', { method: 'POST', body: JSON.stringify({ user_id: userId, keep_access: keepAccess, new_links: newLinks }) })
    },
    async makeLink(): Promise<FriendLink> {
      return apiFetch('/v1/friend-links', { method: 'POST' })
    },
    async turnOffLink(id: string): Promise<void> {
      return apiFetch(`/v1/friend-links/${id}`, { method: 'DELETE' })
    },
    /** Who a link is from. The token goes in the body, never the path. */
    async look(token: string): Promise<FriendLinkLook> {
      return apiFetch('/v1/friend-links/look', { method: 'POST', body: JSON.stringify({ token }) })
    },
    async accept(token: string): Promise<{ person: Person }> {
      return apiFetch('/v1/friend-links/accept', { method: 'POST', body: JSON.stringify({ token }) })
    },
  },

  photoShares: {
    async list(entryId: string): Promise<PhotoShare[]> {
      return apiFetch(`/v1/entries/${entryId}/photo-shares`)
    },
    /** A link, or with a friend straight into their photo inbox. */
    async create(entryId: string, photoIds: string[], friendId?: string): Promise<PhotoShare> {
      return apiFetch(`/v1/entries/${entryId}/photo-shares`, { method: 'POST', body: JSON.stringify({ photo_ids: photoIds, friend_id: friendId }) })
    },
    async turnOff(id: string): Promise<void> {
      return apiFetch(`/v1/photo-shares/${id}`, { method: 'DELETE' })
    },
    /** Open a link while signed in. The token goes in the body, never the path. */
    async claim(token: string): Promise<{ received: number; of: number }> {
      return apiFetch('/v1/photo-shares/claim', { method: 'POST', body: JSON.stringify({ token }) })
    },
  },

  /** The Photos page: several of your own photos at once, and the deleted ones (row 156). */
  dataExport: {
    async overview(drafts: boolean): Promise<ExportOverview> {
      return apiFetch(`/v1/export?drafts=${drafts}`)
    },
    /** Asked for before a download. The proof goes with each ticket, for 15 minutes. */
    async signInAgain(what: { password: string } | { id_token: string }): Promise<{ proof: string }> {
      return apiFetch('/v1/export/sign-in-again', { method: 'POST', body: JSON.stringify(what) })
    },
    /** For one file; sent back in a form by `fetchFile`, once. */
    async ticket(part: ExportPart, choices: ExportChoices, proof: string): Promise<{ ticket: string }> {
      return apiFetch('/v1/export/ticket', { method: 'POST', body: JSON.stringify({ part, choices, proof }) })
    },
    /** `onProblem`: the answer wasn't a file. Nothing says when it was. */
    fetchFile(ticket: string, onProblem: () => void): void {
      postForFile(`${API_BASE}/v1/export/file`, { ticket }, onProblem)
    },
  },
  photoLibrary: {
    /** All of them, or none. */
    async deleteAll(photoIds: string[]): Promise<void> {
      return apiFetch('/v1/photos/delete', { method: 'POST', body: JSON.stringify({ photo_ids: photoIds }) })
    },
    /** All of them to a day, or none. Without a time ("20:30") each keeps its own. */
    async setDate(photoIds: string[], day: string, time: string | null): Promise<void> {
      // The page shows each photo on the day it was here.
      const time_zone = Intl.DateTimeFormat().resolvedOptions().timeZone
      return apiFetch('/v1/photos/date', { method: 'POST', body: JSON.stringify({ photo_ids: photoIds, day, time, time_zone }) })
    },
    /** What the photos themselves say again. */
    async ownDate(photoIds: string[]): Promise<void> {
      return apiFetch('/v1/photos/own-date', { method: 'POST', body: JSON.stringify({ photo_ids: photoIds }) })
    },
    /** For one zip file of the originals; sent back in a form by `fetchZip`, once. */
    async downloadTicket(photoIds: string[]): Promise<{ ticket: string }> {
      const time_zone = Intl.DateTimeFormat().resolvedOptions().timeZone
      return apiFetch('/v1/photos/download', { method: 'POST', body: JSON.stringify({ photo_ids: photoIds, time_zone }) })
    },
    /** `onProblem`: the answer wasn't a file. Nothing says when it was. */
    fetchZip(ticket: string, onProblem: () => void): void {
      postForFile(`${API_BASE}/v1/photos/download/file`, { ticket }, onProblem)
    },
    /** Those that you can open. */
    async entriesOf(photoId: string): Promise<PhotoEntry[]> {
      return apiFetch(`/v1/photos/${photoId}/entries`)
    },
    /** Newest deleted first. */
    async deleted(): Promise<DeletedPhoto[]> {
      return apiFetch('/v1/photos/deleted')
    },
    async restore(photoIds: string[]): Promise<RestoredPhotos> {
      return apiFetch('/v1/photos/restore', { method: 'POST', body: JSON.stringify({ photo_ids: photoIds }) })
    },
    /** Entries that take your photos, nearest to a day first. What you look for goes in the
     *  body: addresses are logged. */
    async places(near: string | null, words: string): Promise<PhotoPlaces> {
      return apiFetch('/v1/photo-entries', { method: 'POST', body: JSON.stringify({ near, words }) })
    },
    /** Their own copies, at once. */
    async send(photoIds: string[], friendId: string): Promise<{ sent: number; already: number }> {
      return apiFetch('/v1/photos/send', { method: 'POST', body: JSON.stringify({ photo_ids: photoIds, friend_id: friendId }) })
    },
  },

  photoInbox: {
    /** Everything waiting, or one diary's guest photos. Newest first. */
    async list(diaryId?: string): Promise<PhotoInbox> {
      return apiFetch(`/v1/photo-inbox${diaryId ? `?diary_id=${encodeURIComponent(diaryId)}` : ''}`)
    },
  },

  receivedPhotos: {
    async remove(id: string): Promise<void> {
      return apiFetch(`/v1/received-photos/${id}`, { method: 'DELETE' })
    },
    async add(
      id: string,
      target: { diary_id: string; entry_id: string } | { diary_id: string; entry_date: string },
    ): Promise<{ entry_id: string; photo_id: string }> {
      return apiFetch(`/v1/received-photos/${id}/add`, { method: 'POST', body: JSON.stringify(target) })
    },
  },

  guestPhotos: {
    /** The decrypted picture, fetched with the sign-in header: an <img> can't send it. */
    image: (id: string, kind: 'thumb' | 'full' = 'thumb'): Promise<Blob> =>
      apiFetchBlob(`/v1/guest-photos/${id}/image?kind=${kind}`, PICTURE_LIMIT_MS[kind === 'thumb' ? 'small' : 'big']),
    async add(id: string, target: { entry_id: string } | { entry_date: string }): Promise<{ entry_id: string; photo_id: string }> {
      return apiFetch(`/v1/guest-photos/${id}/add`, { method: 'POST', body: JSON.stringify(target) })
    },
    async remove(id: string): Promise<void> {
      return apiFetch(`/v1/guest-photos/${id}`, { method: 'DELETE' })
    },
  },

  parties: {
    async list(diaryId: string): Promise<PartySummary[]> {
      return apiFetch(`/v1/diaries/${diaryId}/parties`)
    },
    async create(diaryId: string, data: PartyFields & { title: string; party_date: string; start_time: string }): Promise<Party> {
      return apiFetch(`/v1/diaries/${diaryId}/parties`, { method: 'POST', body: JSON.stringify(data) })
    },
    async get(id: string): Promise<Party> {
      return apiFetch(`/v1/parties/${id}`)
    },
    async update(id: string, data: PartyFields): Promise<Party> {
      return apiFetch(`/v1/parties/${id}`, { method: 'PATCH', body: JSON.stringify(data) })
    },
    async remove(id: string): Promise<void> {
      return apiFetch(`/v1/parties/${id}`, { method: 'DELETE' })
    },
    async publish(id: string): Promise<Party> {
      return apiFetch(`/v1/parties/${id}/publish`, { method: 'POST' })
    },
    async unpublish(id: string): Promise<Party> {
      return apiFetch(`/v1/parties/${id}/unpublish`, { method: 'POST' })
    },
    async cancel(id: string): Promise<Party> {
      return apiFetch(`/v1/parties/${id}/cancel`, { method: 'POST' })
    },
    async uncancel(id: string): Promise<Party> {
      return apiFetch(`/v1/parties/${id}/uncancel`, { method: 'POST' })
    },
    async linkOff(id: string): Promise<Party> {
      return apiFetch(`/v1/parties/${id}/link/off`, { method: 'POST' })
    },
    async newLink(id: string): Promise<Party> {
      return apiFetch(`/v1/parties/${id}/link/new`, { method: 'POST' })
    },
    /** Tells a friend: their bell opens the invitation's page. */
    async send(id: string, friendId: string): Promise<Party> {
      return apiFetch(`/v1/parties/${id}/send`, { method: 'POST', body: JSON.stringify({ user_id: friendId }) })
    },
    /** The signed-in member's answer: never send a name. */
    async rsvp(id: string, data: RsvpIn): Promise<Party> {
      return apiFetch(`/v1/parties/${id}/rsvp`, { method: 'POST', body: JSON.stringify(data) })
    },
    async deleteMyRsvp(id: string): Promise<void> {
      return apiFetch(`/v1/parties/${id}/rsvp`, { method: 'DELETE' })
    },
    async addQuestion(partyId: string, body: { prompt: string; kind: PartyQuestion['kind']; choices: string[] }): Promise<Party> {
      return apiFetch(`/v1/parties/${partyId}/questions`, { method: 'POST', body: JSON.stringify(body) })
    },
    /** Choices sent with their `id` are kept with their answers; ones left out are deleted. */
    async updateQuestion(
      questionId: string,
      body: { prompt?: string; choices?: { id?: string; label: string }[] },
    ): Promise<Party> {
      return apiFetch(`/v1/party-questions/${questionId}`, { method: 'PATCH', body: JSON.stringify(body) })
    },
    /** Deletes the question and its answers; fetch the party again afterwards. */
    async deleteQuestion(questionId: string): Promise<void> {
      return apiFetch(`/v1/party-questions/${questionId}`, { method: 'DELETE' })
    },
    /** A manager removes someone else's answer. */
    async removeRsvp(rsvpId: string): Promise<void> {
      return apiFetch(`/v1/party-rsvps/${rsvpId}`, { method: 'DELETE' })
    },
  },

  feed: {
    async list(cursor?: string): Promise<FeedPage> {
      return apiFetch(`/v1/feed${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`)
    },
    /** The newest entries, as many as one answer holds: to see which on screen are gone. */
    async newest(): Promise<FeedPage> {
      return apiFetch('/v1/feed?limit=30')
    },
    async seen(upTo: string): Promise<void> {
      return apiFetch('/v1/feed/seen', { method: 'POST', body: JSON.stringify({ up_to: upTo }) })
    },
    async summary(): Promise<FeedSummary> {
      return apiFetch('/v1/feed/summary')
    },
  },

  /** Phone notices. The browser's push address goes in bodies only, never in a URL. */
  push: {
    async state(): Promise<{ available: boolean; public_key: string | null }> {
      return apiFetch('/v1/auth/me/push')
    },
    async turnOn(subscription: PushSubscriptionJSON): Promise<void> {
      return apiFetch('/v1/auth/me/push', { method: 'PUT', body: JSON.stringify(subscription) })
    },
    async check(endpoint: string): Promise<{ on: boolean }> {
      return apiFetch('/v1/auth/me/push/check', { method: 'POST', body: JSON.stringify({ endpoint }) })
    },
    async turnOff(endpoint: string): Promise<void> {
      return apiFetch('/v1/auth/me/push/off', { method: 'POST', body: JSON.stringify({ endpoint }) })
    },
  },

  onThisDay: {
    /** From the diaries other people share with you. */
    async feed(): Promise<OnThisDay> {
      return apiFetch('/v1/feed/on-this-day')
    },
    async diary(diaryId: string): Promise<OnThisDay> {
      return apiFetch(`/v1/diaries/${diaryId}/on-this-day`)
    },
  },

  // A day can hint at a family's religion, so it goes in the body, never in the address.
  specialDays: {
    async suggested(diaryId: string): Promise<{ days: SpecialDay[] }> {
      return apiFetch(`/v1/diaries/${diaryId}/special-days`)
    },
    /** Makes the draft, or finds the entry that already covers the day. */
    async addEntry(diaryId: string, day: string): Promise<{ entry_id: string }> {
      return apiFetch(`/v1/diaries/${diaryId}/special-days/entry`, { method: 'POST', body: JSON.stringify({ day }) })
    },
    async list(): Promise<SpecialDayList> {
      return apiFetch('/v1/special-days')
    },
    /** The boxes in a diary's settings: the child's own days, with your own choices. */
    async childs(diaryId: string): Promise<{ days: { day: string; name: string; on: boolean }[] }> {
      return apiFetch(`/v1/diaries/${diaryId}/special-days/childs`)
    },
    /** Suggest it from now on, or never again. `diaryId` for the child's own days, and only for them. */
    async turn(day: string, on: boolean, diaryId?: string): Promise<void> {
      return apiFetch('/v1/special-days/choice', { method: 'PUT', body: JSON.stringify({ day, on, diary_id: diaryId }) })
    },
    /** "Not this year"; `skipped` false undoes it. `diaryId` as for `turn`. */
    async skip(day: string, date: string, skipped: boolean, diaryId?: string): Promise<void> {
      return apiFetch('/v1/special-days/skip', { method: 'PUT', body: JSON.stringify({ day, date, skipped, diary_id: diaryId }) })
    },
  },

  selfShares: {
    /** Every draft that is about to share itself, in the diaries you can edit, soonest first. */
    async list(): Promise<{ entries: RunningShare[] }> {
      return apiFetch('/v1/self-shares')
    },
  },

  bell: {
    async list(): Promise<{ notices: Notice[]; as_of: string }> {
      return apiFetch('/v1/bell')
    },
    /** `upTo`: the list's `as_of`; anything later stays new. */
    async seen(upTo: string): Promise<void> {
      return apiFetch('/v1/bell/seen', { method: 'POST', body: JSON.stringify({ up_to: upTo }) })
    },
  },

  talk: {
    /** `before`: `earlier` of what is already shown. */
    async get(entryId: string, before?: string): Promise<Talk> {
      return apiFetch(`/v1/entries/${entryId}/talk${before ? `?before=${encodeURIComponent(before)}` : ''}`)
    },
    /** The entry's comments are on screen, as they were at `upTo` (their `as_of`). */
    async seen(entryId: string, upTo: string): Promise<void> {
      return apiFetch(`/v1/entries/${entryId}/talk/seen`, { method: 'POST', body: JSON.stringify({ up_to: upTo }) })
    },
    /** Your own diary: which entries have something new. */
    async newIn(diaryId: string): Promise<NewTalk> {
      return apiFetch(`/v1/diaries/${diaryId}/talk/new`)
    },
    async allSeen(diaryId: string, upTo: string): Promise<void> {
      return apiFetch(`/v1/diaries/${diaryId}/talk/seen`, { method: 'POST', body: JSON.stringify({ up_to: upTo }) })
    },
    async react(entryId: string, kind: ReactionKind): Promise<Reaction[]> {
      return apiFetch(`/v1/entries/${entryId}/reaction`, { method: 'PUT', body: JSON.stringify({ kind }) })
    },
    async unreact(entryId: string): Promise<Reaction[]> {
      return apiFetch(`/v1/entries/${entryId}/reaction`, { method: 'DELETE' })
    },
    async reactToComment(entryId: string, commentId: string, kind: ReactionKind): Promise<Reaction[]> {
      return apiFetch(`/v1/entries/${entryId}/comments/${commentId}/reaction`, { method: 'PUT', body: JSON.stringify({ kind }) })
    },
    async unreactToComment(entryId: string, commentId: string): Promise<Reaction[]> {
      return apiFetch(`/v1/entries/${entryId}/comments/${commentId}/reaction`, { method: 'DELETE' })
    },
    /** `replyTo`: the comment it goes under. */
    async comment(entryId: string, body: string, picked: Mentionable[] = [], gifSlug?: string, replyTo?: string): Promise<TalkComment> {
      const mentions = picked.map(({ id, opens }) => ({ user_id: id, opens }))
      return apiFetch(`/v1/entries/${entryId}/comments`, { method: 'POST', body: JSON.stringify({ body, mentions, gif_slug: gifSlug, reply_to: replyTo }) })
    },
    async mentionable(entryId: string): Promise<Mentionable[]> {
      return apiFetch(`/v1/entries/${entryId}/mentionable`)
    },
    async deleteComment(entryId: string, commentId: string): Promise<void> {
      return apiFetch(`/v1/entries/${entryId}/comments/${commentId}`, { method: 'DELETE' })
    },
  },

  people: {
    /** The picture of someone whose diary you are in. */
    async avatar(userId: string): Promise<Blob> {
      return apiFetchBlob(`/v1/people/${encodeURIComponent(userId)}/avatar`)
    },
  },

  diaries: {
    /** You opened this diary, which someone shares with you: its entries are no longer new. */
    async entriesSeen(id: string): Promise<void> {
      return apiFetch(`/v1/diaries/${id}/entries/seen`, { method: 'POST' })
    },
    /** One of this diary's entries is on screen. Its other new entries stay new. */
    async looked(id: string): Promise<void> {
      return apiFetch(`/v1/diaries/${id}/looked`, { method: 'POST' })
    },
    async list(): Promise<Diary[]> {
      return apiFetch('/v1/diaries')
    },
    async get(id: string): Promise<Diary> {
      return apiFetch(`/v1/diaries/${id}`)
    },
    async create(data: {
      name: string
      timezone: string
      subject_name?: string | null
      subject_relation?: string | null
      birth_date?: string | null
      voice_override?: string | null
      tone_hint?: string
      scan_interval_minutes?: number
      name_rule_enabled?: boolean
    }): Promise<Diary> {
      return apiFetch('/v1/diaries', { method: 'POST', body: JSON.stringify(data) })
    },
    async patch(id: string, data: {
      name?: string
      timezone?: string
      subject_name?: string | null
      subject_relation?: string | null
      birth_date?: string | null
      voice_override?: string | null
      tone_hint?: string
      scan_interval_minutes?: number
      scan_enabled?: boolean
      lat?: number | null
      lon?: number | null
      location_name?: string | null
    }): Promise<Diary> {
      return apiFetch(`/v1/diaries/${id}`, { method: 'PATCH', body: JSON.stringify(data) })
    },
    async triggerScan(
      id: string,
      options?: { past_days?: number; future_days?: number },
    ): Promise<{ queued: boolean; alreadyRunning: boolean }> {
      try {
        await apiFetch(`/v1/diaries/${id}/scan/run`, {
          method: 'POST',
          body: options ? JSON.stringify(options) : undefined,
        })
        return { queued: true, alreadyRunning: false }
      } catch (e: unknown) {
        const msg = e instanceof Error ? e.message : ''
        if (msg.includes('scan_in_progress') || msg.includes('409')) {
          return { queued: false, alreadyRunning: true }
        }
        throw e
      }
    },
    async getScanConfig(id: string): Promise<ScanConfig> {
      return apiFetch(`/v1/diaries/${id}/scan`)
    },
    /** Owner only. Asks Google, so it can take a moment. */
    async getCalendars(id: string): Promise<CalendarChoices> {
      return apiFetch(`/v1/diaries/${id}/calendars`)
    },
    async setCalendars(id: string, calendarIds: string[]): Promise<CalendarChoices> {
      return apiFetch(`/v1/diaries/${id}/calendars`, {
        method: 'PUT',
        body: JSON.stringify({ calendar_ids: calendarIds }),
      })
    },
    async listScanRuns(id: string): Promise<ScanRun[]> {
      return apiFetch(`/v1/diaries/${id}/scan/runs`)
    },
    async triggerBackfill(
      id: string,
      from_date: string,
      to_date: string,
    ): Promise<BackfillRun | { alreadyRunning: true }> {
      try {
        return await apiFetch<BackfillRun>(`/v1/diaries/${id}/scan/backfill`, {
          method: 'POST',
          body: JSON.stringify({ from_date, to_date, sources: ['google_calendar'] }),
        })
      } catch (e: unknown) {
        const msg = e instanceof Error ? e.message : ''
        if (msg.includes('scan_in_progress') || (e instanceof ApiError && e.status === 409)) {
          return { alreadyRunning: true }
        }
        throw e
      }
    },
    async getBackfillRun(id: string, runId: string): Promise<BackfillRun> {
      return apiFetch(`/v1/diaries/${id}/scan/backfill/${runId}`)
    },
    async cancelBackfillRun(id: string, runId: string): Promise<BackfillRun> {
      return apiFetch(`/v1/diaries/${id}/scan/backfill/${runId}`, { method: 'DELETE' })
    },
    async delete(id: string): Promise<Diary> {
      return apiFetch(`/v1/diaries/${id}`, { method: 'DELETE' })
    },
    async listTrash(): Promise<Diary[]> {
      return apiFetch('/v1/diaries/trash')
    },
    async restore(id: string): Promise<Diary> {
      return apiFetch(`/v1/diaries/${id}/restore`, { method: 'POST' })
    },
  },

  entries: {
    async list(diaryId: string, params: Record<string, string> = {}): Promise<Entry[]> {
      const q = new URLSearchParams(params).toString()
      const answers = await apiFetch<EntryAnswer[]>(`/v1/diaries/${diaryId}/entries${q ? '?' + q : ''}`)
      return answers.map(readEntry)
    },
    /** Entries with every word in their title or text. In the body: addresses are logged. */
    async search(diaryId: string, q: string): Promise<EntrySearchResult> {
      return apiFetch(`/v1/diaries/${diaryId}/entries/search`, { method: 'POST', body: JSON.stringify({ q }) })
    },
    /** The entries that cover a day of the month; without one, the newest month with an entry. */
    async month(diaryId: string, month?: string | null): Promise<DiaryMonth> {
      return apiFetch(`/v1/diaries/${diaryId}/entries/month${month ? `?month=${month}` : ''}`)
    },
    async create(
      diaryId: string,
      data: {
        entry_date: string
        entry_end_date?: string | null
        title?: string | null
        body_markdown?: string | null
      },
    ): Promise<Entry> {
      return apiFetch(`/v1/diaries/${diaryId}/entries`, { method: 'POST', body: JSON.stringify(data) })
    },
    /** Pending AI drafts of a diary, by entry id; a finished entry is absent. */
    async aiStatus(diaryId: string): Promise<Record<string, AiStatus>> {
      const r = await apiFetch<{ entries: Record<string, AiStatus> }>(`/v1/diaries/${diaryId}/entries/ai-status`)
      return r.entries
    },
    /**
     * Row 100: drafts new for the caller (not seen since they last opened the Draft list),
     * and how many the AI is writing now. Same endpoint as aiStatus; a viewer gets zeros.
     */
    async draftSummary(diaryId: string): Promise<{ newDrafts: number; writing: number }> {
      const r = await apiFetch<{ entries: Record<string, AiStatus>; new_drafts?: number }>(
        `/v1/diaries/${diaryId}/entries/ai-status`,
      )
      return { newDrafts: r.new_drafts ?? 0, writing: Object.keys(r.entries).length }
    },
    /** Row 100: the caller opened this diary's Draft list; its drafts are no longer new for them. */
    async markDraftsSeen(diaryId: string): Promise<void> {
      await apiFetch(`/v1/diaries/${diaryId}/drafts/seen`, { method: 'POST' })
    },
    async get(id: string): Promise<Entry> {
      return readEntry(await apiFetch<EntryAnswer>(`/v1/entries/${id}`))
    },
    async patch(id: string, data: EntryPatch): Promise<Entry> {
      return apiFetch(`/v1/entries/${id}`, { method: 'PATCH', body: JSON.stringify(data) })
    },
    async delete(id: string): Promise<void> {
      return apiFetch(`/v1/entries/${id}`, { method: 'DELETE' })
    },
    /** Row 148: your friends, the lately tagged first. */
    async taggable(id: string): Promise<Person[]> {
      return apiFetch(`/v1/entries/${id}/taggable`)
    },
    async whoCanSee(id: string): Promise<WhoCanSeeList> {
      return apiFetch(`/v1/entries/${id}/who-can-see`)
    },
    /** Everyone tagged in it now. Who goes in the body: addresses are logged. */
    async tag(id: string, userId: string): Promise<Person[]> {
      return apiFetch(`/v1/entries/${id}/tags`, { method: 'POST', body: JSON.stringify({ user_id: userId }) })
    },
    async untag(id: string, userId: string): Promise<void> {
      return apiFetch(`/v1/entries/${id}/tags/remove`, { method: 'POST', body: JSON.stringify({ user_id: userId }) })
    },
    async restore(id: string): Promise<Entry> {
      return apiFetch(`/v1/entries/${id}/restore`, { method: 'POST' })
    },
    async listTrash(diaryId: string): Promise<Entry[]> {
      return apiFetch(`/v1/diaries/${diaryId}/entries/trash`)
    },
    /** The waiting drafts in full, oldest day first. 404 for a viewer. */
    async waitingDrafts(diaryId: string, cursor?: string): Promise<WaitingDrafts> {
      return apiFetch(`/v1/diaries/${diaryId}/drafts${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`)
    },
    /**
     * Publishes a draft. An entry that is published already comes back as it is. With the
     * `review_version` on screen, publishes only what was read: 409 `draft_changed` when the
     * draft is no longer what that version says.
     */
    async publish(id: string, audience: Audience = 'everyone', reviewVersion?: string | null): Promise<Entry> {
      return apiFetch(`/v1/entries/${id}/publish`, {
        method: 'POST',
        body: JSON.stringify({ audience, ...(reviewVersion ? { version: reviewVersion } : {}) }),
      })
    },
    async setAudience(id: string, audience: Audience): Promise<Entry> {
      return apiFetch(`/v1/entries/${id}/audience`, { method: 'PUT', body: JSON.stringify({ audience }) })
    },
    /** Moves a draft to the trash; 409 `not_a_draft` when someone published it meanwhile. */
    async discardDraft(id: string): Promise<void> {
      return apiFetch(`/v1/entries/${id}?only_draft=true`, { method: 'DELETE' })
    },
    async unpublish(id: string): Promise<Entry> {
      return apiFetch(`/v1/entries/${id}/unpublish`, { method: 'POST' })
    },
    /** It never shares itself. 409 `already_shared` when it went out a moment before. */
    async keepAsDraft(id: string): Promise<SelfShare> {
      return apiFetch(`/v1/entries/${id}/self-share/stop`, { method: 'POST' })
    },
    async regenerate(id: string): Promise<Entry> {
      return apiFetch(`/v1/entries/${id}/regenerate`, { method: 'POST' })
    },
    async acceptSuggestion(id: string): Promise<Entry> {
      return apiFetch(`/v1/entries/${id}/suggestion/accept`, { method: 'POST' })
    },
    async dismissSuggestion(id: string): Promise<Entry> {
      return apiFetch(`/v1/entries/${id}/suggestion`, { method: 'DELETE' })
    },
  },

  developerMessages: {
    /** Row 111: a message to the developers. 429 with code too_many_messages past 3 a day. */
    async send(body: string, callbackEmail: string): Promise<{ id: string; created_at: string }> {
      return apiFetch('/v1/developer-messages', {
        method: 'POST',
        body: JSON.stringify({ body, callback_email: callbackEmail }),
      })
    },
  },

  geocode: {
    /** City search. Throws ApiError with status 503 when search is down. In the body: addresses are logged. */
    async search(q: string): Promise<GeocodeResult[]> {
      return apiFetch('/v1/geocode', { method: 'POST', body: JSON.stringify({ q }) })
    },
  },

  integrations: {
    async getGoogleAuthUrl(scopes = 'calendar', returnTo?: string): Promise<{ url: string }> {
      const q = new URLSearchParams({ scopes })
      if (returnTo) q.set('return_to', returnTo)
      return apiFetch(`/v1/integrations/google/authorize?${q.toString()}`)
    },
    async list(): Promise<Integration[]> {
      return apiFetch('/v1/integrations')
    },
    async disconnectGoogle(): Promise<void> {
      return apiFetch('/v1/integrations/google', { method: 'DELETE' })
    },
  },

  photoImports: {
    async create(entryId: string): Promise<{ id: string; picker_uri: string; status: PhotoImportStatus }> {
      return apiFetch(`/v1/entries/${entryId}/photo-imports`, { method: 'POST' })
    },
    async get(id: string): Promise<PhotoImport> {
      return apiFetch(`/v1/photo-imports/${id}`)
    },
    async cancel(id: string): Promise<void> {
      await apiFetch(`/v1/photo-imports/${id}/cancel`, { method: 'POST' })
    },
    async listForEntry(entryId: string): Promise<PhotoImport[]> {
      return apiFetch(`/v1/entries/${entryId}/photo-imports`)
    },
    /** Row 110: a pick from the Photos page, into the library, onto no entry. */
    async createForLibrary(): Promise<{ id: string; picker_uri: string; status: PhotoImportStatus }> {
      return apiFetch('/v1/photo-imports', { method: 'POST' })
    },
    async listForLibrary(): Promise<PhotoImport[]> {
      return apiFetch('/v1/photo-imports')
    },
    async dismiss(id: string): Promise<void> {
      await apiFetch(`/v1/photo-imports/${id}/dismiss`, { method: 'POST' })
    },
  },

  calendarEvents: {
    async list(
      diaryId: string,
      params: { attached?: boolean; from?: string; to?: string; limit?: number } = {},
    ): Promise<CalendarEventSummary[]> {
      const q = new URLSearchParams()
      if (params.attached !== undefined) q.set('attached', String(params.attached))
      if (params.from) q.set('from', params.from)
      if (params.to) q.set('to', params.to)
      if (params.limit) q.set('limit', String(params.limit))
      const qs = q.toString()
      return apiFetch(`/v1/diaries/${diaryId}/calendar-events${qs ? '?' + qs : ''}`)
    },

    async createFromEvent(diaryId: string, eventId: string): Promise<Entry> {
      return apiFetch(`/v1/diaries/${diaryId}/entries/from-event`, {
        method: 'POST',
        body: JSON.stringify({ event_id: eventId }),
      })
    },
  },

  rules: {
    async list(diaryId: string): Promise<Rule[]> {
      return apiFetch(`/v1/diaries/${diaryId}/rules`)
    },

    async create(diaryId: string, body: RuleCreate): Promise<Rule> {
      return apiFetch(`/v1/diaries/${diaryId}/rules`, {
        method: 'POST',
        body: JSON.stringify(body),
      })
    },

    async get(ruleId: string): Promise<Rule> {
      return apiFetch(`/v1/rules/${ruleId}`)
    },

    async patch(ruleId: string, body: Partial<RuleCreate>): Promise<Rule> {
      return apiFetch(`/v1/rules/${ruleId}`, {
        method: 'PATCH',
        body: JSON.stringify(body),
      })
    },

    async delete(ruleId: string): Promise<void> {
      return apiFetch(`/v1/rules/${ruleId}`, { method: 'DELETE' })
    },

    async preview(diaryId: string, body: { condition: RuleCondition; options?: RuleOptions }): Promise<RulePreview> {
      return apiFetch(`/v1/diaries/${diaryId}/rules/preview`, {
        method: 'POST',
        body: JSON.stringify(body),
      })
    },

    /** Whether there are enough published entries for the AI to learn from. Sends it nothing. */
    async suggestionsReady(diaryId: string): Promise<{ ready: boolean }> {
      return apiFetch(`/v1/diaries/${diaryId}/rules/suggestions`)
    },

    /** Ask the AI for rules. Can take a minute. 429 suggestion_limit: today's tries are used. */
    async suggest(diaryId: string): Promise<{ suggestions: RuleSuggestion[] }> {
      return apiFetch(`/v1/diaries/${diaryId}/rules/suggestions`, { method: 'POST' })
    },

    /** The title to ask "Always add ...?" about after a manual pick; null: nothing to ask. */
    async getAlways(entryId: string): Promise<{ title: string | null }> {
      return apiFetch(`/v1/entries/${entryId}/always-rule`)
    },

    /** Yes to that question. *title* is the one that was shown; 409 when it isn't offered. */
    async makeAlways(entryId: string, title: string): Promise<Rule> {
      return apiFetch(`/v1/entries/${entryId}/always-rule`, {
        method: 'POST',
        body: JSON.stringify({ title }),
      })
    },

    async apply(ruleId: string, days: number): Promise<{ queued: boolean }> {
      return apiFetch(`/v1/rules/${ruleId}/apply`, {
        method: 'POST',
        body: JSON.stringify({ days }),
      })
    },
  },

  /** The plans, for the public plans page. */
  plans: {
    list: (): Promise<PublicPlan[]> => apiFetch('/v1/plans'),
  },

  photos: {
    /**
     * Upload one image: the raw bytes are the request body (no multipart).
     * XHR rather than fetch so we get upload progress. A token about to end is refreshed
     * first (the server refuses it before reading the photo, which can look like a dropped
     * connection); on 401 it is refreshed once and the upload retried.
     *
     * `uploadId`: a random id for this pick, repeated when the same photo is sent again, so
     * the server stores it once. `owner`: the account that picked it (getTokenSubject);
     * the photo is never sent under another one. `entryId`: the entry it is for, so that it
     * needs room on the diary owner's plan.
     */
    upload: async (
      file: Blob,
      onProgress?: (p: number) => void,
      { uploadId, owner, entryId }: { uploadId?: string; owner?: string | null; entryId?: string } = {},
    ): Promise<UploadedPhoto> => {
      const query = entryId ? `?entry_id=${encodeURIComponent(entryId)}` : ''
      const attempt = (retryOn401: boolean): Promise<UploadedPhoto> =>
        new Promise<UploadedPhoto>((resolve, reject) => {
          const xhr = new XMLHttpRequest()
          xhr.open('POST', `${API_BASE}/v1/photos${query}`)
          xhr.withCredentials = true
          xhr.timeout = UPLOAD_TIMEOUT_MS
          xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream')
          if (uploadId) xhr.setRequestHeader('X-Upload-Id', uploadId)
          if (_accessToken) xhr.setRequestHeader('Authorization', `Bearer ${_accessToken}`)
          let stallTimer: ReturnType<typeof setTimeout> | undefined
          const clearStall = () => {
            if (stallTimer !== undefined) clearTimeout(stallTimer)
            stallTimer = undefined
          }
          const armStall = () => {
            clearStall()
            stallTimer = setTimeout(() => {
              stallTimer = undefined
              xhr.abort()
            }, UPLOAD_STALL_MS)
          }
          xhr.upload.onprogress = (e) => {
            armStall()
            if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total)
          }
          xhr.upload.onload = armStall
          // Promise settlement is once-only, so an abort the stall timer triggers is safe.
          const netFail = () => {
            clearStall()
            reject(new Error('upload network error'))
          }
          xhr.onerror = netFail
          xhr.onabort = netFail
          xhr.ontimeout = netFail
          xhr.onload = () => {
            clearStall()
            if (xhr.status >= 200 && xhr.status < 300) {
              try {
                resolve(JSON.parse(xhr.responseText) as UploadedPhoto)
              } catch {
                reject(new Error('upload failed: bad response'))
              }
              return
            }
            if (xhr.status === 401 && retryOn401) {
              freshToken().then(() => attempt(false)).then(resolve, reject)
              return
            }
            const retryAfter = parseRetryAfter(xhr.getResponseHeader('Retry-After'))
            parseApiError({
              status: xhr.status,
              json: async () => JSON.parse(xhr.responseText),
            }).then((err) => {
              err.retryAfter = retryAfter
              if (mustAgreeFirst(err)) afterAgreeing(err, null, () => attempt(true)).then(resolve, reject)
              else reject(err)
            })
          }
          armStall()
          xhr.send(file)
        })
      const sameAccount = () => {
        if (owner && _tokenSubject !== owner) throw new ApiError(401, 'unauthorized', 'unauthorized')
      }
      const freshToken = async () => {
        const refreshed = await refreshAccessToken()
        if (refreshed === 'unreachable') throw new Error('upload network error')
        if (refreshed === 'refused') throw new ApiError(401, 'unauthorized', 'unauthorized')
        sameAccount()
      }
      if (_tokenEndsAt !== null && Date.now() > _tokenEndsAt - TOKEN_MARGIN_MS) await freshToken()
      sameAccount()
      return attempt(true)
    },

    /**
     * The photo an earlier, interrupted upload with this id did store, or null. It is the
     * same request with no photo in it, so it costs next to nothing on a bad connection, and
     * its answer can always be read: a refusal (429, 401) that comes while a photo is still
     * being sent can look like a dropped connection.
     */
    findUpload: async (ids: { uploadId: string; owner: string | null }): Promise<Photo | null> => {
      try {
        return await api.photos.upload(new Blob([]), undefined, ids)
      } catch (e) {
        if (e instanceof ApiError && e.status === 415) return null
        throw e
      }
    },
    /** Whether a photo added to this entry still fits on the diary owner's plan. */
    storageForEntry: (entryId: string): Promise<PhotoStorageRoom> =>
      apiFetch(`/v1/entries/${entryId}/photo-storage`),

    /** `screen`: at most 1280 px, for the Feed. */
    get: (photoId: string, kind: PhotoKind = 'full'): Promise<Blob> =>
      kind === 'deleted'
        ? apiFetchBlob(`/v1/photos/deleted/${photoId}/thumb`, PICTURE_LIMIT_MS.small)
        : apiFetchBlob(`/v1/photos/${photoId}?kind=${kind}`, PICTURE_LIMIT_MS[kind === 'thumb' ? 'small' : 'big']),

    /** The file as you uploaded it, with the date and place in it. Your own photos only. */
    original: (photoId: string): Promise<Blob> => apiFetchBlob(`/v1/photos/${photoId}?kind=original`, PICTURE_LIMIT_MS.original),

    /** Full size, to save: without location or camera data, whoever asks. */
    copy: (photoId: string): Promise<Blob> => apiFetchBlob(`/v1/photos/${photoId}/copy`, PICTURE_LIMIT_MS.original),

    delete: (photoId: string) =>
      apiFetch<void>(`/v1/photos/${photoId}`, { method: 'DELETE' }),

    listForUser: (near?: string): Promise<LibraryPhoto[]> =>
      apiFetch<LibraryPhoto[]>(near ? `/v1/photos?near=${encodeURIComponent(near)}` : '/v1/photos'),

    attachToEntry: (entryId: string, photoId: string, position?: number) =>
      apiFetch<AttachedPhoto>(`/v1/entries/${entryId}/photos`, {
        method: 'POST',
        body: JSON.stringify({ photo_id: photoId, position }),
      }),

    detachFromEntry: (entryId: string, photoId: string) =>
      apiFetch<void>(`/v1/entries/${entryId}/photos/${photoId}`, {
        method: 'DELETE',
      }),
  },
}

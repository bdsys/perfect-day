import { ApiError } from '../api'
import {
  limitColor, formatResetDate, diaryLimitNote, limitMessage, readOnlyBanner,
  PHOTO_LIMIT_NOTE, BACKFILL_LIMIT_NOTE, peopleCounter, peopleLimitNote,
  STORAGE_FULL_NOTE, formatGB, storageUse,
  formatFileSize,
} from '../plan'

describe('limitColor', () => {
  it.each([
    [0, 5, 'green'],
    [1, 5, 'yellow'],
    [4, 5, 'yellow'],
    [5, 5, 'red'],
    [7, 5, 'red'],
    [0, 1, 'green'],
    [1, 1, 'red'],
  ])('used %i of %i is %s', (used, limit, color) => {
    expect(limitColor(used, limit)).toBe(color)
  })
})

describe('formatResetDate', () => {
  const originalTz = process.env.TZ
  afterEach(() => {
    if (originalTz === undefined) delete process.env.TZ
    else process.env.TZ = originalTz
  })

  it('reads the date as a calendar date, not shifted by the local zone', () => {
    process.env.TZ = 'America/Los_Angeles'
    // Guard: the zone really took effect, so the test would catch a local-time bug.
    expect(new Date('2026-12-01').getDate()).toBe(30)
    expect(formatResetDate('2026-12-01')).toBe('Dec 1')
  })
})

describe('diaryLimitNote', () => {
  it('singular and plural', () => {
    expect(diaryLimitNote('Free', 1)).toBe('Free plan: 1 diary.')
    expect(diaryLimitNote('Plus', 2)).toBe('Plus plan: 2 diaries.')
  })
})

describe('limitColor edge', () => {
  it('a zero limit is already red', () => {
    expect(limitColor(0, 0)).toBe('red')
  })
})

describe('null plan copy', () => {
  it('diaryLimitNote and readOnlyBanner fall back to "your plan"', () => {
    expect(diaryLimitNote(null, 1)).toBe('Your plan: 1 diary.')
    expect(diaryLimitNote(null, 2)).toBe('Your plan: 2 diaries.')
    expect(readOnlyBanner(null)).toBe(
      'This diary is read-only on your plan. Upgrade, or delete another diary, to use it again.',
    )
  })
})

describe('limitMessage', () => {
  const tl = (details: Record<string, unknown>) => new ApiError(403, 'tier_limit', 'tier_limit', details)

  it('is null for anything that is not a tier_limit ApiError', () => {
    expect(limitMessage(new Error('x'))).toBeNull()
    expect(limitMessage(new ApiError(500, 'boom'))).toBeNull()
    expect(limitMessage(new ApiError(403, 'nope', 'forbidden'))).toBeNull()
    expect(limitMessage('tier_limit')).toBeNull()
  })

  it('plan_limit_note for photo requests', () => {
    expect(limitMessage(tl({ source: 'photo_request', limit: 1 }))).toBe(
      'Your plan keeps 1 photo request open at a time. Turn one off, or wait for one to end.',
    )
    expect(limitMessage(tl({ source: 'photo_request', limit: 5 }))).toBe(
      'Your plan keeps 5 photo requests open at a time. Turn one off, or wait for one to end.',
    )
    expect(limitMessage(tl({ source: 'photo_share', limit: 3 }))).toBe(
      'Your plan keeps 3 unopened photo links at a time. Turn one off, or wait for one to be opened.',
    )
  })

  it('maps every source', () => {
    expect(limitMessage(tl({ source: 'ai_draft', resets_on: '2026-12-01' }))).toBe(
      'No AI drafts left this month. Resets Dec 1.',
    )
    expect(limitMessage(tl({ source: 'ai_draft' }), { plan_name: 'Free', resets_on: '2027-01-01' })).toBe(
      'No AI drafts left this month. Resets Jan 1.',
    )
    expect(limitMessage(tl({ source: 'ai_draft' }))).toBe('No AI drafts left this month.')
    expect(limitMessage(tl({ source: 'photo' }))).toBe(PHOTO_LIMIT_NOTE)
    expect(limitMessage(tl({ source: 'diary', limit: 1 }))).toBe('Your plan: 1 diary.')
    expect(limitMessage(tl({ source: 'diary', limit: 2 }), { plan_name: 'Plus', resets_on: '2026-12-01' })).toBe(
      'Plus plan: 2 diaries.',
    )
    expect(limitMessage(tl({ source: 'diary_read_only' }), { plan_name: 'Plus', resets_on: '2026-12-01' })).toBe(
      readOnlyBanner('Plus'),
    )
    expect(limitMessage(tl({ source: 'backfill' }))).toBe(BACKFILL_LIMIT_NOTE)
    expect(limitMessage(tl({ source: 'party', resets_on: '2026-12-01' }))).toBe(
      'Free plan: 1 invitation a month. You can make another on Dec 1.',
    )
    expect(limitMessage(tl({ source: 'party' }), { plan_name: 'Free', resets_on: '2027-01-01' })).toBe(
      'Free plan: 1 invitation a month. You can make another on Jan 1.',
    )
    expect(limitMessage(tl({ source: 'something_new' }))).toBe("Your plan doesn't include this.")
    expect(limitMessage(new ApiError(403, 'tier_limit', 'tier_limit'))).toBe("Your plan doesn't include this.")
  })

  it('BACKFILL_LIMIT_NOTE is the agreed copy', () => {
    expect(BACKFILL_LIMIT_NOTE).toBe('Backfill is on Plus and Family. Free scans look back 90 days.')
  })
})

describe('photo storage', () => {
  const GB = 1_000_000_000
  it.each([
    [0, '0 GB'],
    [1, 'less than 0.1 GB'],
    [0.1 * GB, '0.1 GB'],
    [0.99 * GB, '0.9 GB'], // never "1 GB" before it is
    [3 * GB, '3 GB'],
    [12.9 * GB, '12 GB'],
    [345 * GB, '345 GB'],
  ])('%i bytes is %s', (bytes, text) => {
    expect(formatGB(bytes)).toBe(text)
  })

  const use = (used: number, photos: number) =>
    storageUse({ used_bytes: used, limit_bytes: 3 * GB, photos, near_full: false, full: false })
  it('says how much is used, and about how many photos', () => {
    expect(use(0.4 * GB, 183)).toBe('You use 0.4 GB of 3 GB, about 180 photos.')
    expect(use(0.2 * GB, 1)).toBe('You use 0.2 GB of 3 GB, 1 photo.')
    expect(use(0, 0)).toBe('You use 0 GB of 3 GB, 0 photos.')
  })

  it('a refusal says what stays, and never whose plan it is', () => {
    const refused = new ApiError(403, 'tier_limit', 'tier_limit', { source: 'storage', limit: 3 * GB })
    expect(limitMessage(refused, { plan_name: 'Free' })).toBe(STORAGE_FULL_NOTE)
    expect(STORAGE_FULL_NOTE).toMatch(/everything already here stays/i)
    expect(STORAGE_FULL_NOTE).not.toMatch(/plan|your/i)
  })
})

describe('sharing copy', () => {
  it('peopleCounter', () => {
    expect(peopleCounter(2, 3)).toBe('Shared with 2 of 3 people')
    expect(peopleCounter(1, 3)).toBe('Shared with 1 of 3 people')
    expect(peopleCounter(2, null)).toBe('Shared with 2 people')
    expect(peopleCounter(1, null)).toBe('Shared with 1 person')
  })

  it('peopleLimitNote', () => {
    expect(peopleLimitNote('Free', 3)).toBe('Free plan: 3 people per diary.')
  })

  it('limitMessage handles people and editor', () => {
    const people = new ApiError(403, 'tier_limit', 'tier_limit', { source: 'people', limit: 3 })
    expect(limitMessage(people, { plan_name: 'Free', resets_on: '2026-12-01' })).toBe('Free plan: 3 people per diary.')
    const editor = new ApiError(403, 'tier_limit', 'tier_limit', { source: 'editor' })
    expect(limitMessage(editor)).toBe('Editors are on the Family plan.')
  })
})

it.each([[900, '1 KB'], [85_000, '85 KB'], [2_430_000, '2.4 MB'], [1_250_000_000, '1.3 GB']])('a file of %i bytes is %s', (bytes, said) => {
  expect(formatFileSize(bytes)).toBe(said)
})

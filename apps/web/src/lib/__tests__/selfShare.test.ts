import type { SelfShare } from '../api'
import { sharesItself, waitingText, whenShared, withPeople } from '../selfShare'

const NOW = new Date(2026, 11, 14, 16, 10) // the browser's own time
const at = (day: number, h: number, m: number) => new Date(2026, 11, day, h, m).toISOString()

it.each([
  [at(15, 16, 10), 'tomorrow at 4:10 PM'],
  [at(14, 23, 59), 'today at 11:59 PM'],
  [at(15, 0, 0), 'tomorrow at 12:00 AM'],
  [at(14, 16, 10), 'in the next few minutes'], // the task looks every five minutes
  [at(14, 15, 0), 'in the next few minutes'],
  [at(16, 0, 30), 'on Wednesday at 12:30 AM'], // the night the clocks go forward
  [null, 'in about 24 hours'], // the clock starts within minutes
])('%s is said as "%s"', (when, said) => {
  // Newer browsers put a narrow space before PM.
  expect(whenShared(when, NOW).replace(/\s/g, ' ')).toBe(said)
})

it('counts the people', () => {
  expect(withPeople(1)).toBe('with 1 person')
  expect(withPeople(2)).toBe('with 2 people')
})

const state = (s: Partial<SelfShare>): SelfShare => ({ state: 'waiting', reason: null, shares_at: null, people: 2, ...s })

it('is about to share itself only while nothing holds it back', () => {
  expect(sharesItself(state({ state: 'scheduled' }))).toBe(true)
  expect(sharesItself(state({}))).toBe(false)
  expect(sharesItself(state({ state: 'off' }))).toBe(false)
  expect(sharesItself(null)).toBe(false)
  expect(sharesItself(undefined)).toBe(false)
})

it('says why a draft waits, for every reason the API has', () => {
  const reasons = ['kept', 'older', 'read_only', 'private', 'event_gone', 'nobody', 'before_people', 'tagged', 'writing', 'no_story', 'words', 'suggestion', 'no_photo'] as const
  for (const reason of reasons) expect(waitingText(state({ reason }))).toMatch(/\.$/)
  expect(waitingText(state({ reason: 'no_photo' }))).toBe('Add a photo and this shares itself 24 hours later.')
  expect(waitingText(state({ reason: 'words' }))).toBe('This has words to check, so it waits for you.')
  expect(waitingText(state({ state: 'off' }))).toBeNull()
  expect(waitingText(state({ state: 'scheduled' }))).toBeNull()
})

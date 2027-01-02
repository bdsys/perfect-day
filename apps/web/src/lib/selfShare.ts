/** Row 169: drafts that share themselves, in the words families see (services/self_share.py). */
import type { SelfShare, WaitingReason } from './api'

/** "tomorrow at 4:10 PM". Null: a photo was added just now, and the day starts within minutes. */
export function whenShared(sharesAt: string | null, now: Date): string {
  if (!sharesAt) return 'in about 24 hours'
  const at = new Date(sharesAt)
  if (at <= now) return 'in the next few minutes'
  const next = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1)
  const day =
    at.toDateString() === now.toDateString() ? 'today'
    : at.toDateString() === next.toDateString() ? 'tomorrow'
    : `on ${at.toLocaleDateString('en-US', { weekday: 'long' })}` // the night the clocks go forward
  return `${day} at ${at.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })}`
}

export const withPeople = (n: number): string => `with ${n} ${n === 1 ? 'person' : 'people'}`

export const sharesItself = (s: SelfShare | null | undefined): s is SelfShare => s?.state === 'scheduled'

export const TOO_LATE = 'Too late: it was shared a moment ago. You can still unpublish it.'

const WAITS: Record<WaitingReason, string> = {
  kept: 'This stays a draft until you publish it.',
  older: 'This was here before the rule shared automatically, so it waits for you.',
  read_only: 'This diary is read-only right now, so nothing shares itself.',
  private: 'Its event is private in Google Calendar, or may be, so it waits for you.',
  event_gone: 'Its event was moved or removed, so it waits for you.',
  nobody: 'Nobody is in this diary yet, so there is nobody to share it with.',
  before_people: 'Its photos are from before anyone else was in this diary, so it waits for you.',
  tagged: 'Somebody who isn’t in this diary is tagged, so it waits for you.',
  writing: 'The AI is still writing this.',
  no_story: 'This has no story yet, so it waits for you.',
  words: 'This has words to check, so it waits for you.',
  suggestion: 'The AI suggested another version, so this waits for you.',
  no_photo: 'Add a photo and this shares itself 24 hours later.',
}

/** Why a draft of an automatic rule isn't going out by itself. */
export function waitingText(s: SelfShare | null | undefined): string | null {
  return s?.state === 'waiting' && s.reason ? WAITS[s.reason] : null
}

const CHANGED = 'perfect-day:self-share'

/** An entry was kept as a draft or shared on this page: the banner and the list look again. */
export function selfShareChanged(entryId: string): void {
  window.dispatchEvent(new CustomEvent(CHANGED, { detail: entryId }))
}

export function onSelfShareChange(changed: (entryId: string) => void): () => void {
  const listener = (e: Event) => changed((e as CustomEvent<string>).detail)
  window.addEventListener(CHANGED, listener)
  return () => window.removeEventListener(CHANGED, listener)
}

import { whenShared, withPeople } from './selfShare'
import type { Notice, Reaction, ReactionKind, TalkCounts } from '@/lib/api'

/** "Talk" is an entry's reactions and comments together (row 122). */
export const REACTIONS: { kind: ReactionKind; emoji: string; label: string }[] = [
  { kind: 'like', emoji: '👍', label: 'Like' },
  { kind: 'love', emoji: '❤️', label: 'Love' },
  { kind: 'laugh', emoji: '😂', label: 'Laugh' },
  { kind: 'cry', emoji: '😢', label: 'Cry' },
  { kind: 'yay', emoji: '🎉', label: 'Yay' },
]

/** "Ana", "Ana and Leo", "You, Ana and Leo". */
export function listNames(names: string[]): string {
  if (names.length < 2) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** "❤️ You, Ana and Grandpa Joe · 😂 Leo": everyone, you first. */
export function reactionSummary(reactions: Reaction[]): string {
  return REACTIONS.map(({ kind, emoji }) => {
    const these = reactions.filter((r) => r.kind === kind)
    const names = [
      ...these.filter((r) => r.mine).map(() => 'You'),
      ...these.filter((r) => !r.mine).map((r) => r.name),
    ]
    return names.length > 0 ? `${emoji} ${listNames(names)}` : ''
  })
    .filter(Boolean)
    .join(' · ')
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`
}

/** "3 reactions · 2 comments"; empty when there are none. */
export function countsLine({ reactions, comments }: TalkCounts): string {
  return [reactions > 0 && plural(reactions, 'reaction'), comments > 0 && plural(comments, 'comment')]
    .filter(Boolean)
    .join(' · ')
}

/** "2 new comments", "1 new reaction": only those there are. */
export function newTalkParts({ reactions, comments }: TalkCounts): string[] {
  return [
    ...(comments > 0 ? [plural(comments, 'new comment')] : []),
    ...(reactions > 0 ? [plural(reactions, 'new reaction')] : []),
  ]
}

/** The last whole day before photos deleted at *iso* are erased for good: "January 28". */
function restorableUntil(iso: string): string {
  const day = new Date(iso)
  day.setDate(day.getDate() + 29)
  return day.toLocaleDateString(undefined, { month: 'long', day: 'numeric' })
}

/** One line of the bell. Never what the comment or the draft says. */
export function noticeText(n: Notice): string {
  if (n.kind === 'drafts') return `${plural(n.drafts, 'new draft')} to look at in ${n.diary_name}`
  if (n.kind === 'special_day') {
    const { name, childs, is_today } = n.special_day!
    // "Emma’s birthday", "Birthday" or "5 months old": "It’s 5 months old" would not do.
    if (childs) return is_today ? `${name} today. Add an entry?` : `${name}: add an entry?`
    return is_today ? `It’s ${name}. Add an entry?` : `Add an entry for ${name}?`
  }
  if (n.kind === 'friend') return `You and ${n.names[0]} are friends now`
  if (n.kind === 'diary_shared') return `${n.names[0]} shared ${n.diary_name} with you`
  const photos = n.photos === 1 ? 'a photo' : `${n.photos} photos`
  if (n.kind === 'photos') return `${n.names[0]} sent you ${photos}`
  if (n.kind === 'wish_list') return `${n.names[0]} sent you a wish list: '${n.page_title}'`
  if (n.kind === 'party') return `${n.names[0]} sent you an invitation: '${n.page_title}'`
  if (n.kind === 'self_share' || n.kind === 'self_shared') {
    const what = n.entry_title?.trim() ? `'${n.entry_title.trim()}'` : `An entry in ${n.diary_name}`
    const people = withPeople(n.people ?? 0)
    return n.kind === 'self_shared'
      ? `${what} was shared ${people}`
      : `${what} will be shared ${people} ${whenShared(n.shares_at ?? null, new Date())}`
  }
  const title = n.entry_title?.trim()
  const entry = title ? `'${title}'` : `an entry${n.diary_name ? ` in ${n.diary_name}` : ''}`
  if (n.kind === 'tagged') return `${n.names[0]} tagged you in ${entry}`
  if (n.kind === 'tagged_friend') return `${n.names[0]} tagged ${n.names[1]} in ${entry}`
  if (n.kind === 'photos_sent') {
    return `${n.names[0]} sent ${n.names[1]} ${photos} from ${n.entry_id ? entry : 'an entry that was deleted'}`
  }
  if (n.kind === 'photos_deleted') {
    const one = n.photos === 1
    const where = n.entry_id ? entry : `${plural(n.entries ?? 0, 'entry', 'entries')} in ${n.diary_name}`
    const gone = `${n.names[0]} deleted ${photos} that ${one ? 'was' : 'were'} on ${where}`
    return n.can_come_back ? `${gone}. Only ${n.names[0]} can restore ${one ? 'it' : 'them'}, until ${restorableUntil(n.at)}.` : gone
  }
  const more = n.names.length - 2
  const who = more > 0 ? `${n.names[0]}, ${n.names[1]} and ${plural(more, 'other')}` : listNames(n.names)
  if (n.kind === 'comment') return `${who} commented on ${entry}`
  if (n.kind === 'mentioned') return `${n.names[0]} mentioned you in ${entry}`
  if (n.kind === 'also_commented') return `${who} also commented on ${entry}`
  if (n.kind === 'replied') return `${who} replied to your comment on ${entry}`
  if (n.kind === 'reply') return `${who} replied to a comment on ${entry}`
  if (n.kind === 'also_replied') return `${who} also replied to a comment on ${entry}`
  const emojis = REACTIONS.filter((r) => n.reactions.includes(r.kind)).map((r) => r.emoji)
  const what = n.kind === 'comment_reactions' ? `your comment on ${entry}` : entry
  return `${who} reacted ${emojis.join(' ')} to ${what}`
}

/** Where a line leads: the entry at its comments, or at the one it is about, the page to review the diary's drafts, or for a
 *  special day the diary with its card, or your diaries when more than one has no entry for it;
 *  your friends, or the diary a friend shared (row 147); the entry for a tag (row 148). */
export function noticeHref(n: Notice): string {
  if (n.kind === 'friend') return '/profile/friends'
  if (n.kind === 'diary_shared') return `/diaries/${n.diary_id}`
  if (n.kind === 'special_day') return n.diary_id ? `/diaries/${n.diary_id}` : '/diaries'
  if (n.kind === 'photos') return '/photo-inbox'
  if (n.kind === 'wish_list' || n.kind === 'party') return n.page_path!
  if ((n.kind === 'photos_sent' || n.kind === 'photos_deleted') && !n.entry_id) return `/diaries/${n.diary_id}`
  if (n.kind === 'self_share' || n.kind === 'self_shared') return `/entries/${n.entry_id}`
  if (n.kind === 'tagged' || n.kind === 'tagged_friend' || n.kind === 'photos_sent' || n.kind === 'photos_deleted') return `/entries/${n.entry_id}`
  if (n.kind === 'drafts') return `/diaries/${n.diary_id}/review`
  return `/entries/${n.entry_id}#${n.comment_id ? `comment-${n.comment_id}` : 'comments'}`
}

/** "just now", "5 min ago", "2 h ago", then the weekday, then the date. */
export function timeAgo(iso: string, now: Date): string {
  const at = new Date(iso)
  const minutes = Math.floor((now.getTime() - at.getTime()) / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  if (minutes < 24 * 60) return `${Math.floor(minutes / 60)} h ago`
  if (minutes < 7 * 24 * 60) return at.toLocaleDateString(undefined, { weekday: 'long' })
  return at.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

const SHOW_COMMENTS = 'perfect-day:show-comments'
const SHOW_DRAFTS = 'perfect-day:show-drafts'
const SHOW_ENTRY = 'perfect-day:show-entry'
const SHOW_TAGS = 'perfect-day:show-tags'
const SHOW_INBOX = 'perfect-day:show-photo-inbox'

/** Calls `show` when `event` is sent for this id; returns how to stop. */
function on(event: string, id: string, show: () => void): () => void {
  const listener = (e: Event) => {
    if ((e as CustomEvent<string>).detail === id) show()
  }
  window.addEventListener(event, listener)
  return () => window.removeEventListener(event, listener)
}

/** A notice was tapped for the entry already on screen: a link there would bring in nothing new. */
export function showComments(entryId: string, commentId?: string | null): void {
  window.dispatchEvent(new CustomEvent(SHOW_COMMENTS, { detail: { entryId, commentId } }))
}

/** Calls `show` when that happens for this entry, with the comment it was about if it was about
 *  one; returns how to stop. */
export function onShowComments(entryId: string, show: (commentId?: string | null) => void): () => void {
  const listener = (e: Event) => {
    const { detail } = e as CustomEvent<{ entryId: string; commentId?: string | null }>
    if (detail.entryId === entryId) show(detail.commentId)
  }
  window.addEventListener(SHOW_COMMENTS, listener)
  return () => window.removeEventListener(SHOW_COMMENTS, listener)
}

/** The same for the entry itself: who is tagged in it changed (row 148). */
export function showEntry(entryId: string): void {
  window.dispatchEvent(new CustomEvent(SHOW_ENTRY, { detail: entryId }))
}

export function onShowEntry(entryId: string, show: () => void): () => void {
  return on(SHOW_ENTRY, entryId, show)
}

/** The same for its "With" line: who is tagged can be changed there (row 151). */
export function showTags(entryId: string): void {
  window.dispatchEvent(new CustomEvent(SHOW_TAGS, { detail: entryId }))
}

export function onShowTags(entryId: string, show: () => void): () => void {
  return on(SHOW_TAGS, entryId, show)
}

/** The same for a diary's drafts, already on screen to review (row 128). */
export function showDrafts(diaryId: string): void {
  window.dispatchEvent(new CustomEvent(SHOW_DRAFTS, { detail: diaryId }))
}

export function onShowDrafts(diaryId: string, show: () => void): () => void {
  return on(SHOW_DRAFTS, diaryId, show)
}

/** The same for the photo inbox: a friend sent photos (row 147). */
export function showPhotoInbox(): void {
  window.dispatchEvent(new CustomEvent(SHOW_INBOX, { detail: '' }))
}

export function onShowPhotoInbox(show: () => void): () => void {
  return on(SHOW_INBOX, '', show)
}

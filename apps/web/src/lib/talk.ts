import type { Reaction, ReactionKind, TalkCounts } from '@/lib/api'

/** "Talk" is an entry's reactions and comments together (row 122). */
export const REACTIONS: { kind: ReactionKind; emoji: string; label: string }[] = [
  { kind: 'like', emoji: '👍', label: 'Like' },
  { kind: 'love', emoji: '❤️', label: 'Love' },
  { kind: 'laugh', emoji: '😂', label: 'Laugh' },
  { kind: 'cry', emoji: '😢', label: 'Cry' },
  { kind: 'yay', emoji: '🎉', label: 'Yay' },
]

/** "Ana", "Ana and Leo", "You, Ana and Leo". */
function listNames(names: string[]): string {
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

export function plural(n: number, one: string): string {
  return `${n} ${one}${n === 1 ? '' : 's'}`
}

/** "3 reactions · 2 comments"; empty when there are none. */
export function countsLine({ reactions, comments }: TalkCounts): string {
  return [reactions > 0 && plural(reactions, 'reaction'), comments > 0 && plural(comments, 'comment')]
    .filter(Boolean)
    .join(' · ')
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

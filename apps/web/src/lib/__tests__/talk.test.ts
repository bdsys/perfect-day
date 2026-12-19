import type { Reaction } from '@/lib/api'
import { countsLine, REACTIONS, reactionSummary, timeAgo } from '@/lib/talk'

const r = (kind: Reaction['kind'], name: string, mine = false): Reaction => ({ kind, name, mine })

it('offers the five reactions in order', () => {
  expect(REACTIONS.map((x) => `${x.emoji} ${x.label}`)).toEqual(['👍 Like', '❤️ Love', '😂 Laugh', '😢 Cry', '🎉 Yay'])
})

it.each([
  [[], ''],
  [[r('love', 'Ana')], '❤️ Ana'],
  [[r('laugh', 'Leo'), r('love', 'Ana'), r('love', 'Grandpa Joe'), r('love', 'Mary', true)], '❤️ You, Ana and Grandpa Joe · 😂 Leo'],
  [[r('yay', 'Leo'), r('like', 'Mary', true)], '👍 You · 🎉 Leo'],
])('names everyone who reacted, you first', (reactions, line) => {
  expect(reactionSummary(reactions)).toBe(line)
})

const now = new Date('2026-12-18T12:00:00')
const before = (minutes: number) => new Date(now.getTime() - minutes * 60_000).toISOString()

it.each([
  [0, 'just now'],
  [-5, 'just now'], // a phone whose clock is behind
  [1, '1 min ago'],
  [59, '59 min ago'],
  [60, '1 h ago'],
  [23 * 60 + 59, '23 h ago'],
  [24 * 60, 'Thursday'],
  [6 * 24 * 60, 'Saturday'],
  [7 * 24 * 60, 'Dec 11'],
])('%s minutes ago', (minutes, words) => {
  expect(timeAgo(before(minutes), now)).toBe(words)
})

it.each([
  [0, 0, ''],
  [1, 0, '1 reaction'],
  [3, 2, '3 reactions · 2 comments'],
  [0, 1, '1 comment'],
])('counts for a list: %s and %s', (reactions, comments, line) => {
  expect(countsLine({ reactions, comments })).toBe(line)
})

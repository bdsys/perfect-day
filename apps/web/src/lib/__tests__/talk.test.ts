import type { Notice, Reaction } from '@/lib/api'
import { countsLine, noticeHref, noticeText, REACTIONS, reactionSummary, timeAgo } from '@/lib/talk'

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

describe('what a notice says', () => {
  const notice = (over: Partial<Notice>): Notice => ({
    kind: 'comment', entry_id: 'e1', entry_title: 'Swings at Maple Park', diary_id: 'd1', diary_name: "Nora's Diary", drafts: 0,
    names: ['Ana'], reactions: [], at: '2026-12-18T10:00:00Z', is_new: true, ...over,
  })

  it.each<[Partial<Notice>, string]>([
    [{}, "Ana commented on 'Swings at Maple Park'"],
    [{ kind: 'tagged_friend', names: ['Uma', 'Kate'] }, "Uma tagged Kate in 'Swings at Maple Park'"],
    [{ kind: 'tagged' }, "Ana tagged you in 'Swings at Maple Park'"],
    [{ kind: 'tagged', entry_title: null }, "Ana tagged you in an entry in Nora's Diary"],
    [{ kind: 'tagged', entry_title: null, diary_name: null }, 'Ana tagged you in an entry'],
    [{ kind: 'mentioned' }, "Ana mentioned you in 'Swings at Maple Park'"],
    [{ kind: 'replied' }, "Ana replied to your comment on 'Swings at Maple Park'"],
    [{ kind: 'reply' }, "Ana replied to a comment on 'Swings at Maple Park'"],
    [{ kind: 'also_replied', entry_title: null, diary_name: null }, 'Ana also replied to a comment on an entry'],
    [{ kind: 'comment_reactions', names: ['Ana', 'Leo'], reactions: ['laugh', 'love'] }, "Ana and Leo reacted ❤️ 😂 to your comment on 'Swings at Maple Park'"],
    [{ kind: 'also_commented', entry_title: ' ', diary_name: null }, 'Ana also commented on an entry'],
    [{ kind: 'also_commented' }, "Ana also commented on 'Swings at Maple Park'"],
    [{ entry_title: null }, "Ana commented on an entry in Nora's Diary"],
    [{ entry_title: '  ' }, "Ana commented on an entry in Nora's Diary"],
    [{ kind: 'reactions', reactions: ['love'] }, "Ana reacted ❤️ to 'Swings at Maple Park'"],
    [{ kind: 'reactions', names: ['Joe', 'Leo'], reactions: ['love', 'laugh'] }, "Joe and Leo reacted ❤️ 😂 to 'Swings at Maple Park'"],
    [{ kind: 'reactions', names: ['Joe', 'Leo', 'Ana'], reactions: ['yay'] }, "Joe, Leo and 1 other reacted 🎉 to 'Swings at Maple Park'"],
    [{ kind: 'reactions', names: ['Joe', 'Leo', 'Ana', 'Mary'], reactions: ['yay'] }, "Joe, Leo and 2 others reacted 🎉 to 'Swings at Maple Park'"],
    [{ kind: 'drafts', drafts: 1, names: [], entry_id: null, entry_title: null }, "1 new draft to look at in Nora's Diary"],
    [{ kind: 'special_day', special_day: { name: 'Christmas Eve', childs: false, date: '2027-12-24', is_today: true } }, 'It’s Christmas Eve. Add an entry?'],
    [{ kind: 'special_day', special_day: { name: 'Christmas Eve', childs: false, date: '2027-12-24', is_today: false } }, 'Add an entry for Christmas Eve?'],
    [{ kind: 'special_day', special_day: { name: 'Emma’s birthday', childs: true, date: '2027-03-14', is_today: true } }, 'Emma’s birthday today. Add an entry?'],
    [{ kind: 'special_day', special_day: { name: '5 months old', childs: true, date: '2027-03-14', is_today: true } }, '5 months old today. Add an entry?'],
    [{ kind: 'special_day', special_day: { name: '5 months old', childs: true, date: '2027-03-14', is_today: false } }, '5 months old: add an entry?'],
    [{ kind: 'friend', names: ['Kate'], entry_id: null, entry_title: null, diary_id: null, diary_name: null }, 'You and Kate are friends now'],
    [{ kind: 'diary_shared', names: ['Sam'], entry_id: null, entry_title: null }, "Sam shared Nora's Diary with you"],
    [{ kind: 'drafts', drafts: 3, names: [], entry_id: null, entry_title: null }, "3 new drafts to look at in Nora's Diary"],
    [{ kind: 'self_share', names: [], entry_title: 'Zoo', people: 2, shares_at: null }, "'Zoo' will be shared with 2 people in about 24 hours"],
    [{ kind: 'self_share', names: [], entry_title: null, people: 1, shares_at: null }, "An entry in Nora's Diary will be shared with 1 person in about 24 hours"],
    [{ kind: 'self_shared', names: [], entry_title: 'Zoo', people: 2 }, "'Zoo' was shared with 2 people"],
  ])('%j', (over, words) => {
    expect(noticeText(notice(over))).toBe(words)
  })

  it('leads to the entry at its comments, or to the diary at its drafts (row 128)', () => {
    expect(noticeHref(notice({}))).toBe('/entries/e1#comments')
    expect(noticeHref(notice({ kind: 'replied', comment_id: 'c1' }))).toBe('/entries/e1#comment-c1')
    expect(noticeHref(notice({ kind: 'reactions', comment_id: null }))).toBe('/entries/e1#comments')
    expect(noticeHref(notice({ kind: 'drafts', entry_id: null }))).toBe('/diaries/d1/review')
    expect(noticeHref(notice({ kind: 'self_share' }))).toBe('/entries/e1')
    expect(noticeHref(notice({ kind: 'self_shared' }))).toBe('/entries/e1')
    expect(noticeHref(notice({ kind: 'friend', entry_id: null, diary_id: null }))).toBe('/profile/friends')
    expect(noticeHref(notice({ kind: 'diary_shared', entry_id: null }))).toBe('/diaries/d1')
  })
})

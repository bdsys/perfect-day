/** Typing "@ka" to pick a friend (row 148). What is typed opens nothing: only a pick does. */

export interface Mention {
  /** Where the "@" is. */
  start: number
  /** What was typed after it, up to the cursor. */
  query: string
}

// An "@" at the start or after a space or bracket, so an email address is none. It ends with the line.
const TYPING = /(?:^|[\s([{])@(\p{L}[^\n@]{0,60})$/u

/** The name being typed at the cursor, if one is. */
export function mentionAt(text: string, caret: number): Mention | null {
  const query = TYPING.exec(text.slice(0, caret))?.[1]
  return query === undefined ? null : { start: caret - query.length - 1, query }
}

/** Writes the name where "@ka" was, and says where the cursor goes. */
export function insertName(text: string, start: number, caret: number, name: string): { text: string; caret: number } {
  return { text: text.slice(0, start) + name + text.slice(caret), caret: start + name.length }
}

const plain = (s: string) => s.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()

/** The people with a part of their name that starts with what was typed. */
export function matching<T extends { name: string }>(people: T[], query: string): T[] {
  const typed = plain(query)
  return people.filter(({ name }) => {
    const parts = plain(name).split(/\s+/)
    return parts.some((_, i) => parts.slice(i).join(' ').startsWith(typed))
  })
}

// Not the two marks that end an emoji like ❤️ or 1️⃣: one right before a name leaves it a name.
const WORD = /(?![\uFE0F\u20E3])[\p{L}\p{M}\p{N}]/u

/** Where these names are written in a text, as whole words: no Kate in "Katelyn". The longest name
 *  wins, so "Kate Jones" is no "Kate". */
export function namesIn(text: string, names: string[]): { name: string; index: number }[] {
  const longest = names.filter(Boolean).sort((a, b) => b.length - a.length)
  if (longest.length === 0) return []
  const written = new RegExp(longest.map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'gu')
  return [...text.matchAll(written)]
    .map(({ 0: name, index }) => ({ name, index }))
    .filter(({ name, index }) => !WORD.test(text.charAt(index - 1)) && !WORD.test(text.charAt(index + name.length)))
}

/** The picks a text still has: as many people of a name as it is written. When it is one too few,
 *  whoever the entry would open to goes first. */
export function picksIn<T extends { id: string; name: string; opens?: boolean }>(text: string, picks: T[]): T[] {
  const left = namesIn(text, picks.map((p) => p.name)).map((x) => x.name)
  const kept = [...picks.filter((p) => !p.opens), ...picks.filter((p) => p.opens)].filter((p) => {
    const at = left.indexOf(p.name)
    if (at >= 0) left.splice(at, 1)
    return at >= 0
  })
  return picks.filter((p) => kept.includes(p))
}

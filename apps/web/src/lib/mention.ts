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

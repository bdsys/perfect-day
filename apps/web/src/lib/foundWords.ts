/**
 * Which parts of a search result to mark. The words are looked for as the server looks for
 * them (services/find_entries.py): anywhere in the text, whatever the case, accents and curly
 * quotes, and more than MAX_WORDS of them as one phrase. If the two ever differ, only a mark
 * is off: the server decides what is found.
 */
const MAX_WORDS = 10
const STRAIGHT: Record<string, string> = { '‘': "'", '’': "'", '‛': "'", '“': '"', '”': '"', '„': '"' }

function plain(text: string): string {
  return text.replace(/[‘’‛“”„]/g, (c) => STRAIGHT[c]).normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
}

function wordsOf(typed: string): string[] {
  const words = plain(typed).split(/\s+/).filter(Boolean)
  const different = [...new Set(words)]
  return different.length <= MAX_WORDS ? different : [words.join(' ')]
}

const isLetter = (c: string | undefined) => c !== undefined && /[\p{L}\p{N}]/u.test(c)

/** The text cut into parts to mark and parts to leave, in order; together they are the whole text. */
export function foundParts(text: string, typed: string): { text: string; found: boolean }[] {
  const chars = [...text]
  // Where each plain character came from: making text plain changes its length.
  let haystack = ''
  const cameFrom: number[] = []
  chars.forEach((char, i) => {
    const p = plain(char)
    haystack += p
    for (let n = 0; n < p.length; n += 1) cameFrom.push(i)
  })

  const marked = new Set<number>()
  for (const word of wordsOf(typed)) {
    for (let at = haystack.indexOf(word); at >= 0; at = haystack.indexOf(word, at + word.length)) {
      const end = at + word.length
      // "a" is in nearly every word: marked only where it stands alone.
      if (word.length === 1 && (isLetter(haystack[at - 1]) || isLetter(haystack[end]))) continue
      for (let n = at; n < end; n += 1) marked.add(cameFrom[n])
    }
  }

  const parts: { text: string; found: boolean }[] = []
  chars.forEach((char, i) => {
    const last = parts.at(-1)
    // An accent that is its own character stays with its letter.
    const found = last && plain(char) === '' ? last.found : marked.has(i)
    if (last?.found === found) last.text += char
    else parts.push({ text: char, found })
  })
  return parts
}

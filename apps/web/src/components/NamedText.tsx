import type { ReactNode } from 'react'

const WORD = /[\p{L}\p{M}\p{N}]/u

/** *text* with the names of the people tagged marked, wherever they are written (row 150). A name
 *  marked here opens nothing: only the tag does. */
export function NamedText({ text, names }: { text: string; names: string[] }) {
  // The longest first, so "Kate Jones" isn't marked as a "Kate".
  const longest = names.filter(Boolean).sort((a, b) => b.length - a.length)
  if (longest.length === 0) return <>{text}</>
  const written = new RegExp(longest.map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'gu')
  const parts: ReactNode[] = []
  let last = 0
  for (const { 0: name, index } of text.matchAll(written)) {
    const end = index + name.length
    // Not inside another word: no Kate in "Katelyn".
    if (WORD.test(text.charAt(index - 1)) || WORD.test(text.charAt(end))) continue
    parts.push(text.slice(last, index), <span key={index} className="tagged-name">{name}</span>)
    last = end
  }
  return <>{parts}{text.slice(last)}</>
}

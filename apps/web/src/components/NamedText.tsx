import type { ReactNode } from 'react'
import { namesIn } from '@/lib/mention'

/** *text* with the names of the people tagged or mentioned marked, wherever they are written
 *  (row 151). A name marked here opens nothing: only the tag does. */
export function NamedText({ text, names }: { text: string; names: string[] }) {
  const parts: ReactNode[] = []
  let last = 0
  for (const { name, index } of namesIn(text, names)) {
    parts.push(text.slice(last, index), <span key={index} className="tagged-name">{name}</span>)
    last = index + name.length
  }
  return <>{parts}{text.slice(last)}</>
}

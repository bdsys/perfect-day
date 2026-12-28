import type { DraftAudience } from './api'
import { listNames } from './talk'

const MAX_NAMES = 3

/** "Kate, who is tagged" or "Kate and Leo, who are tagged" (row 148). */
export function whoIsTagged(guests: string[]): string {
  return `${listNames(guests)}, who ${guests.length === 1 ? 'is' : 'are'} tagged`
}

/** Who will see an entry once it is published: names for the owner, a number for an editor.
 *  *guests*: the people tagged in it who aren't in the diary. */
export function audienceLine({ people, names, invited }: DraftAudience, guests: string[] = []): string {
  const soon = invited > 0 ? ` ${invited} more ${invited === 1 ? 'is' : 'are'} invited.` : ''
  if (people === 0) {
    if (guests.length > 0) return `${whoIsTagged(guests)}, will see this.${soon}`
    if (invited === 0) return 'Only you can see this.'
    return `Only you can see this until the ${invited === 1 ? 'person' : 'people'} you invited ${invited === 1 ? 'joins' : 'join'}.`
  }
  const shown = names.slice(0, MAX_NAMES)
  const rest = people - shown.length
  const others = rest > 0 ? [`${rest} other ${rest === 1 ? 'person' : 'people'}`] : []
  const too = guests.length > 0 ? `, and so will ${whoIsTagged(guests)}` : ''
  return `${listNames([...shown, ...others])} will see this${too}.${soon}`
}

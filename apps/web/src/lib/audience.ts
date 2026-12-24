import type { DraftAudience } from './api'

const MAX_NAMES = 3

function list(parts: string[]): string {
  return parts.length < 2 ? parts.join('') : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
}

/** Who will see an entry once it is published: names for the owner, a number for an editor. */
export function audienceLine({ people, names, invited }: DraftAudience): string {
  if (people === 0) {
    if (invited === 0) return 'Only you can see this.'
    return `Only you can see this until the ${invited === 1 ? 'person' : 'people'} you invited ${invited === 1 ? 'joins' : 'join'}.`
  }
  const shown = names.slice(0, MAX_NAMES)
  const rest = people - shown.length
  const others = rest > 0 ? [`${rest} other ${rest === 1 ? 'person' : 'people'}`] : []
  const soon = invited > 0 ? ` ${invited} more ${invited === 1 ? 'is' : 'are'} invited.` : ''
  return `${list([...shown, ...others])} will see this.${soon}`
}

/** Who an entry is for (services/entry_access.py in the API), in the words families see. */
import type { EntryStatus } from './api'

/** The label on an entry, for those who can edit the diary. */
export const STATUS_LABELS: Record<EntryStatus, string> = {
  draft: 'draft',
  published: 'published',
  just_us: 'Just for us',
}

export const JUST_US_HELP = 'Only you and the people who can edit this diary will see it.'

export const CONFIRM_PRIVATE =
  'Make this just for us? People who can only view this diary won’t see it any more, or its photos and comments. Some of them may have seen it already.'

export const CONFIRM_EVERYONE =
  'Share this with everyone in the diary? They will see the entry, its photos and all its comments.'

/**
 * What to keep of a list that is on screen, after asking for its first page again: an entry
 * that should be on that page and isn't has been deleted, or isn't for this person any more.
 * Older entries than the page reaches can't be judged and stay.
 */
export function stillThere<T extends { id: string }>(shown: T[], page: T[], hasMore: boolean): T[] {
  const there = new Set(page.map((e) => e.id))
  const last = page.at(-1)
  const lastIndex = last ? shown.findIndex((e) => e.id === last.id) : -1
  // The page can end with one that is new here, such as an entry just added for an earlier day.
  const lastKnown = lastIndex === -1 ? shown.findLastIndex((e) => there.has(e.id)) : lastIndex
  const reach = hasMore ? lastKnown : shown.length
  const kept = shown.filter((e, i) => there.has(e.id) || i > reach)
  return kept.length === shown.length ? shown : kept
}

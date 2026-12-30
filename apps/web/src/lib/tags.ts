import { ApiError } from './api'

const PROBLEMS: Record<string, string> = {
  too_many_tags: 'An entry can have up to 10 people tagged.',
  not_a_friend: 'You aren’t friends with them any more.',
  friend_has_no_name: 'They haven’t filled in their name yet.',
  display_name_required: 'Fill in your name in your profile first, so they know who tagged them.',
}

/** Why a friend couldn't be tagged; null when it is about something else. */
export function tagProblem(e: unknown): string | null {
  return e instanceof ApiError ? (PROBLEMS[e.code ?? ''] ?? null) : null
}

/** Taking a tag off found none: done already. Any other 404 (the entry isn't there, the diary
 *  is in the trash) may leave a tag behind. */
export function isUntagged(e: unknown): boolean {
  return e instanceof ApiError && e.code === 'not_tagged'
}

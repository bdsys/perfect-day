import { ApiError } from '@/lib/api'

/** Plain sentences for the API's invitation reasons. Codes never reach the screen. */
export const PARTY_ERROR_COPY: Record<string, string> = {
  party_full: 'This party has the most answers it can take (100).',
  rsvp_closed: 'RSVPs for this party have closed.',
  party_not_published: 'Publish the invitation first.',
  invalid_rsvp: 'Please check the answer: a Yes needs at least one person, and up to 20 adults and 20 children.',
  invalid_name: 'Please give a name of 1 to 60 letters.',
  invalid_times: 'The end time must be after the start time.',
  gifts_conflict: 'Choose a wish list or "No gifts, please", not both.',
  wish_list_not_published: 'Publish that wish list first.',
  wish_list_not_in_diary: "That wish list isn't in this diary.",
  invalid_poll: 'The questions just changed. Please check your answers and save again.',
  invalid_question: 'Check the question: up to 200 letters, and 2 to 10 different choices.',
  too_many_questions: 'An invitation can have up to 10 questions.',
  rsvp_not_found: 'That answer was already removed.',
}

/** The sentence for `e`: a known reason's copy (`extra` first), else `fallback`. */
export function partyErrorMessage(
  e: unknown,
  fallback = 'Something went wrong',
  extra: Record<string, string> = {},
): string {
  if (e instanceof ApiError && e.code) return extra[e.code] ?? PARTY_ERROR_COPY[e.code] ?? fallback
  return fallback
}

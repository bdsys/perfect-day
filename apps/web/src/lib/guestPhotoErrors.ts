import { ApiError } from '@/lib/api'
import { UPLOAD_INTERRUPTED, isInterrupted } from '@/lib/photoUploadQueue'

export const GENERIC = 'Something went wrong. Please try again.'
export const BUSY_COPY = 'Too many photos are arriving right now. Please try again in a minute.'
export const NAME_COPY = 'Please type your name (up to 60 letters).'

/** Plain sentences for the guest-photo reasons. Codes never reach the screen. */
export const GUEST_PHOTO_ERROR_COPY: Record<string, string> = {
  invalid_name: NAME_COPY,
  diary_full: "This diary isn't taking more photos right now.",
  sender_full: "You've sent 20 photos, the most one person can send here.",
  link_full: 'This page has all the photos it can take.',
  unsupported_mime: "That file isn't a photo we can use.",
  size_exceeds_limit: 'That photo is over 50 MB.',
  photos_closed: "Photos can't be added here any more.",
  busy: BUSY_COPY,
  link_inactive: "This link isn't active any more.",
  sender_not_found: 'We no longer have your photos here. Please start again.',
}

export function isGuestCode(e: unknown, code: string): boolean {
  return e instanceof ApiError && (e.code === code || e.message === code)
}

/** A photo that was cut off on its way, so it goes again. "busy" is a 503 as well, but there the
 * server did answer. */
export function isCutOff(e: unknown): boolean {
  return isInterrupted(e) && !isGuestCode(e, 'busy')
}

/** The sentence for a photo that wasn't sent. */
export function guestUploadErrorMessage(e: unknown): string {
  return isCutOff(e) ? UPLOAD_INTERRUPTED : guestPhotoErrorMessage(e)
}

/** The sentence for `e`; the status decides 413, 415 and 429 even without a code. */
export function guestPhotoErrorMessage(e: unknown): string {
  if (!(e instanceof ApiError)) return GENERIC
  if (e.status === 429) return 'Too many tries. Please wait a little and try again.'
  const byCode = (e.code && GUEST_PHOTO_ERROR_COPY[e.code]) || (e.message && GUEST_PHOTO_ERROR_COPY[e.message])
  if (byCode) return byCode
  if (e.status === 413) return GUEST_PHOTO_ERROR_COPY.size_exceeds_limit
  if (e.status === 415) return GUEST_PHOTO_ERROR_COPY.unsupported_mime
  return GENERIC
}

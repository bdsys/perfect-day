import { ApiError } from '@/lib/api'

/** Why a child's birth date is refused. The keys are the API's reasons, plus `incomplete`. */
export const BIRTH_DATE_MESSAGES = {
  incomplete: 'Finish the birth date, or clear it.',
  birth_date_in_future: 'The birth date can’t be after today.',
  birth_date_too_old: 'That birth date is too long ago. Check the year.',
  birth_date_needs_child: 'A birth date is only for a diary about your child.',
}

/** The API's refusal in words; null when *e* is about something else. */
export function birthDateMessage(e: unknown): string | null {
  if (!(e instanceof ApiError) || !e.code || !Object.hasOwn(BIRTH_DATE_MESSAGES, e.code)) return null
  return BIRTH_DATE_MESSAGES[e.code as keyof typeof BIRTH_DATE_MESSAGES]
}

/** The first and last birth date the form takes: 100 years back to today, on this device's calendar. */
export function birthDateRange(now: Date = new Date()): { min: string; max: string } {
  const monthDay = `${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
  const year = now.getFullYear()
  return { min: `${year - 100}-${monthDay}`, max: `${year}-${monthDay}` }
}

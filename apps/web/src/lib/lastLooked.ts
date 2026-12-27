import type { LastLooked } from '@/lib/api'

/** How recently someone looked at a diary: never finer than a day. */
export const LAST_LOOKED_LABELS: Record<LastLooked, string> = {
  today: 'Today',
  this_week: 'This week',
  this_month: 'Earlier this month',
  before_this_month: 'Not this month',
  not_yet: 'Not yet',
}

/** On Free, in place of the words. */
export const LAST_LOOKED_PLAN_NOTE = 'Seeing when each person last looked is on Plus and Family.'

/** Told to the people it is about, before they accept an invite. */
export const LAST_LOOKED_INVITE_NOTE =
  'The person who keeps this diary may see roughly when you last looked at it, like “Today” or “This week”, but never the time.'

/** The same, in Profile. */
export const LAST_LOOKED_PROFILE_NOTE =
  'When someone shares a diary with you, they may see roughly when you last looked at it, like “Today” or “This week”, but never the time.'

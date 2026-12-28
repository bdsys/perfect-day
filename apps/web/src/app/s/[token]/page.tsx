import type { Metadata } from 'next'
import { headers } from 'next/headers'
import { fetchPublicPage, UNAVAILABLE } from '@/lib/publicApi'
import FriendLanding from './FriendLanding'
import ShareLanding from './ShareLanding'

// Never cached: once someone opens the link, the next visitor must see that.
export const dynamic = 'force-dynamic'

// Chat apps fetch this from their own servers: no name, no count, nothing about the photos.
export const metadata: Metadata = {
  title: 'Perfect Day',
  description: null,
  robots: { index: false, follow: false },
  referrer: 'no-referrer',
  openGraph: { title: 'Perfect Day' },
}

type Props = { params: Promise<{ token: string }> }

/** Caddy sets X-Forwarded-For to exactly the visitor's address. */
async function visitorIp(): Promise<string | null> {
  const xff = (await headers()).get('x-forwarded-for')
  return xff?.split(',')[0]?.trim() || null
}

/** How a friend link's token starts (apps/api/app/services/friends.py). It has nothing to say
 *  before someone signs in, so it isn't looked up here. */
const FRIEND = 'friend-'

/** Links for one person, who signs in first: "Send photos" (tracker row 72) and adding a friend
 *  (row 147). */
export default async function SharePage({ params }: Props) {
  const { token } = await params
  if (token.startsWith(FRIEND)) return <FriendLanding token={token} />
  const page = await fetchPublicPage(token, await visitorIp())
  const initial = page === UNAVAILABLE ? UNAVAILABLE : page?.kind === 'photo_share' ? page.photo_share : null
  return <ShareLanding token={token} initial={initial} />
}

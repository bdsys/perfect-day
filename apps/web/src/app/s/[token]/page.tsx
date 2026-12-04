import type { Metadata } from 'next'
import { headers } from 'next/headers'
import { fetchPublicPage, UNAVAILABLE } from '@/lib/publicApi'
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

/** "Send photos" (tracker row 72): a link for one person, who signs in to get the photos. */
export default async function SharePage({ params }: Props) {
  const { token } = await params
  const page = await fetchPublicPage(token, await visitorIp())
  const initial = page === UNAVAILABLE ? UNAVAILABLE : page?.kind === 'photo_share' ? page.photo_share : null
  return <ShareLanding token={token} initial={initial} />
}

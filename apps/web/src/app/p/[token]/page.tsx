import type { Metadata } from 'next'
import { headers } from 'next/headers'
import { redirect } from 'next/navigation'
import { fetchPublicPage, UNAVAILABLE } from '@/lib/publicApi'
import { formatListDate } from '@/lib/date'
import PublicWishList from './PublicWishList'
import PublicInvitation from './PublicInvitation'
import PublicPhotoRequest from './PublicPhotoRequest'

// Never cached: a claim must show up for the next visitor straight away.
export const dynamic = 'force-dynamic'

type Props = { params: Promise<{ token: string }> }

/** Caddy sets X-Forwarded-For to exactly the visitor's address. */
async function visitorIp(): Promise<string | null> {
  const xff = (await headers()).get('x-forwarded-for')
  return xff?.split(',')[0]?.trim() || null
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { token } = await params
  const page = await fetchPublicPage(token, await visitorIp())
  // Chat apps fetch this from their own servers: title and date only, no image.
  let title = 'Perfect Day'
  if (page && page !== UNAVAILABLE) {
    if (page.kind === 'party') {
      const { party } = page
      title = `${party.cancelled ? 'Cancelled' : "You're invited"}: ${party.title} · ${formatListDate(party.party_date)}`
    } else if (page.kind === 'photo_request') {
      title = `Share your photos · ${formatListDate(page.photo_request.day)}`
    } else if (page.kind === 'photo_share') {
      title = 'Perfect Day' // sent photos: nothing about them in a preview
    } else {
      title = `Wish list: ${page.wish_list.title} · ${formatListDate(page.wish_list.list_date)}`
    }
  }
  return {
    title,
    // null clears the root layout's description, so a preview shows title and date only.
    description: null,
    robots: { index: false, follow: false },
    referrer: 'no-referrer',
    openGraph: { title },
  }
}

export default async function PublicWishListPage({ params }: Props) {
  const { token } = await params
  const page = await fetchPublicPage(token, await visitorIp())
  if (page === UNAVAILABLE) {
    // Not "no longer active": the link may be fine, the API is busy or down.
    return (
      <main className="container" style={{ padding: '2rem 1rem' }}>
        <p>Please try again in a minute.</p>
      </main>
    )
  }
  if (page?.kind === 'photo_share') redirect(`/s/${encodeURIComponent(token)}`)
  if (page?.kind === 'party') return <PublicInvitation token={token} initial={page.party} />
  if (page?.kind === 'photo_request') return <PublicPhotoRequest token={token} initial={page.photo_request} />
  return <PublicWishList token={token} initial={page?.kind === 'wish_list' ? page.wish_list : null} />
}

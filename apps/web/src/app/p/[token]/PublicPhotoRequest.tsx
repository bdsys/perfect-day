'use client'

import { formatListDate } from '@/lib/date'
import type { PublicPhotoRequestData } from '@/lib/publicApi'
import GuestPhotoUpload from '@/components/GuestPhotoUpload'

export default function PublicPhotoRequest({ token, initial }: { token: string; initial: PublicPhotoRequestData }) {
  return (
    <main className="container" style={{ padding: '2rem 1rem', maxWidth: 640 }}>
      <h1>{initial.shared_by ? `${initial.shared_by} asked for your photos` : "You've been asked for your photos"}</h1>
      <p>{`From ${formatListDate(initial.day)}`}</p>
      <GuestPhotoUpload token={token} sharedBy={initial.shared_by} open />
    </main>
  )
}

import type { Metadata } from 'next'
import { HomeGate } from '@/components/HomeGate'
import { HomePage } from '@/home/HomePage'

export const metadata: Metadata = {
  title: 'Perfect Day',
  description:
    'Perfect Day reads your Google Calendar and drafts a short diary entry about what you did. You add the photos, and the family you invite can read it.',
}

export default function Home() {
  return (
    <HomeGate>
      <HomePage />
    </HomeGate>
  )
}

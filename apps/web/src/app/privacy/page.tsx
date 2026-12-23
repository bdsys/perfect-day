import type { Metadata } from 'next'
import { AnswersPage } from '@/components/AnswersPage'
import { PRIVACY_PAGE_TITLE, PRIVACY_SECTIONS, PRIVACY_VERSION } from '@/lib/privacyPage'

/** Row 35: the public privacy policy Google's consent screen links to. */
export const metadata: Metadata = {
  title: `${PRIVACY_PAGE_TITLE} · Perfect Day`,
  description: 'What Perfect Day collects, how it is used, who receives it, how long it is kept, and how to delete it.',
}

export default function PrivacyPage() {
  return <AnswersPage title={PRIVACY_PAGE_TITLE} version={PRIVACY_VERSION} sections={PRIVACY_SECTIONS} />
}

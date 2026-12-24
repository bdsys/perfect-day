import type { Metadata } from 'next'
import { AnswersPage } from '@/components/AnswersPage'
import { TERMS_PAGE_TITLE, TERMS_SECTIONS, TERMS_VERSION } from '@/lib/termsPage'

/** Row 35: the public terms of service, ready for Google's consent screen. */
export const metadata: Metadata = {
  title: `${TERMS_PAGE_TITLE} · Perfect Day`,
  description: 'The terms for using Perfect Day: your account, what you add, what the AI writes, and what we are responsible for.',
}

export default function TermsPage() {
  return <AnswersPage title={TERMS_PAGE_TITLE} version={TERMS_VERSION} sections={TERMS_SECTIONS} />
}

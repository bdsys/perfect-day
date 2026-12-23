import type { Metadata } from 'next'
import AppHeader from '@/components/AppHeader'
import { AiAnswer } from '@/components/AiText'
import { formatTermsDate } from '@/lib/aiPage'
import { PRIVACY_PAGE_TITLE, PRIVACY_SECTIONS, PRIVACY_VERSION } from '@/lib/privacyPage'

/** Row 35: the public privacy policy Google's consent screen links to. */
export const metadata: Metadata = {
  title: `${PRIVACY_PAGE_TITLE} · Perfect Day`,
  description: 'What Perfect Day collects, how it is used, who receives it, how long it is kept, and how to delete it.',
}

export default function PrivacyPage() {
  return (
    <>
      <AppHeader back={{ href: '/', label: '← Perfect Day' }} />

      <div className="page-container ai-page">
        <div className="page-header">
          <h1 className="page-title">{PRIVACY_PAGE_TITLE}</h1>
        </div>
        <p className="limit-note">Last changed {formatTermsDate(PRIVACY_VERSION)}</p>

        {PRIVACY_SECTIONS.map((s) => (
          <section key={s.question}>
            <h2>{s.question}</h2>
            <AiAnswer paragraphs={s.answer} />
          </section>
        ))}
      </div>
    </>
  )
}

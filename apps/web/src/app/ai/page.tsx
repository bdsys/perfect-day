import type { Metadata } from 'next'
import AppHeader from '@/components/AppHeader'
import { AiAnswer } from '@/components/AiText'
import { AI_PAGE_TITLE, AI_SECTIONS, formatTermsDate } from '@/lib/aiPage'

/** Row 95: what the AI does with a family's data, public, in plain questions and answers. */
export const metadata: Metadata = {
  title: `${AI_PAGE_TITLE} · Perfect Day`,
  description: 'What Perfect Day sends to its AI partners, what it never sends, and our promise to tell you first.',
}

export default function AiPage() {
  return (
    <>
      <AppHeader back={{ href: '/', label: '← Perfect Day' }} />

      <div className="page-container ai-page">
        <div className="page-header">
          <h1 className="page-title">{AI_PAGE_TITLE}</h1>
        </div>
        <p className="limit-note">Last changed {formatTermsDate()}</p>

        {AI_SECTIONS.map((s) => (
          <section key={s.question}>
            <h2>{s.question}</h2>
            <AiAnswer paragraphs={s.answer} />
          </section>
        ))}
      </div>
    </>
  )
}

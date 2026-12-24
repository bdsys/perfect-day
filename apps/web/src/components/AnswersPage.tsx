import AppHeader from '@/components/AppHeader'
import { AiAnswer } from '@/components/AiText'
import { formatTermsDate, type AiSection } from '@/lib/aiPage'

/** A public page of headed answers with its date: the privacy policy and the terms (row 35). */
export function AnswersPage({ title, version, sections }: {
  title: string
  version: string
  sections: AiSection[]
}) {
  return (
    <>
      <AppHeader back={{ href: '/', label: '← Perfect Day' }} />

      <div className="page-container ai-page">
        <div className="page-header">
          <h1 className="page-title">{title}</h1>
        </div>
        <p className="limit-note">Last changed {formatTermsDate(version)}</p>

        {sections.map((s) => (
          <section key={s.question}>
            <h2>{s.question}</h2>
            <AiAnswer paragraphs={s.answer} />
          </section>
        ))}
      </div>
    </>
  )
}

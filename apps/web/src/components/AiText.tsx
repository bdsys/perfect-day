import Link from 'next/link'
import type { ReactNode } from 'react'
import { AGREEMENT_TEXT } from '@/lib/aiPage'

/**
 * Plain text with `[label](url)` links, as lib/aiPage.ts writes it (rows 95 and 112).
 * A link to one of our own pages ("/...") stays in the app, or opens in a new tab with newTab; an email address opens the
 * mail app; any other opens in a new tab and sends no referrer.
 */
export function AiText({ text, newTab = false }: { text: string; newTab?: boolean }) {
  const parts: ReactNode[] = []
  const tab = newTab ? { target: '_blank', rel: 'noopener noreferrer' } : {}
  const link = /\[([^\]]+)\]\(([^)]+)\)/g
  let last = 0
  for (const m of text.matchAll(link)) {
    const [whole, label, href] = m
    parts.push(text.slice(last, m.index))
    parts.push(
      href.startsWith('/') ? (
        <Link key={m.index} href={href} {...tab}>{label}</Link>
      ) : href.startsWith('mailto:') ? (
        <a key={m.index} href={href}>{label}</a>
      ) : (
        <a key={m.index} href={href} target="_blank" rel="noopener noreferrer">{label}</a>
      ),
    )
    last = m.index! + whole.length
  }
  parts.push(text.slice(last))
  return <>{parts}</>
}

/** An answer's paragraphs; consecutive "- " lines become one list. */
export function AiAnswer({ paragraphs }: { paragraphs: string[] }) {
  const blocks: ReactNode[] = []
  let items: string[] = []
  const flush = () => {
    if (items.length) {
      blocks.push(
        <ul key={`ul-${blocks.length}`}>
          {items.map((t) => <li key={t}><AiText text={t} /></li>)}
        </ul>,
      )
      items = []
    }
  }
  for (const p of paragraphs) {
    if (p.startsWith('- ')) {
      items.push(p.slice(2))
      continue
    }
    flush()
    blocks.push(<p key={`p-${blocks.length}`}><AiText text={p} /></p>)
  }
  flush()
  return <>{blocks}</>
}

/**
 * The agreement (rows 112 and 35), with its links to the terms, the privacy policy and /ai.
 * On the sign-up form they open in a new tab, so what was typed is kept.
 */
export function AgreementText({ newTab = false }: { newTab?: boolean }) {
  return <AiText text={AGREEMENT_TEXT} newTab={newTab} />
}

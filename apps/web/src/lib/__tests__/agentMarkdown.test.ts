import fs from 'fs'
import path from 'path'
import {
  ROUTE_PATTERNS,
  estimateTokens,
  isPage,
  markdownFor,
  markdownHeaders,
  prefersMarkdown,
} from '@/lib/agentMarkdown'
import { AI_SECTIONS, formatTermsDate } from '@/lib/aiPage'
import { PLAN_ROWS } from '@/lib/plans'
import { PRIVACY_SECTIONS, PRIVACY_VERSION } from '@/lib/privacyPage'
import { TERMS_SECTIONS } from '@/lib/termsPage'

describe('prefersMarkdown', () => {
  it.each([
    ['text/markdown', true],
    ['text/markdown, text/html;q=0.9, */*;q=0.8', true],
    ['text/markdown, text/html', true], // both at 1: an agent that names markdown wants it
    ['text/html, text/markdown;q=1', true],
    ['TEXT/Markdown; charset=utf-8', true],
    ['text/markdown;q=0.5, text/html', false],
    ['text/markdown;q=0', false],
    ['text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8', false], // a browser
    ['*/*', false], // curl
    ['text/*', false],
    ['', false],
  ])('%s → %s', (accept, want) => {
    expect(prefersMarkdown(accept)).toBe(want)
  })

  it('no Accept header → HTML', () => {
    expect(prefersMarkdown(null)).toBe(false)
  })

  it('text/html ranked by text/* only still loses to a higher markdown', () => {
    expect(prefersMarkdown('text/markdown;q=0.9, text/*;q=0.5')).toBe(true)
    expect(prefersMarkdown('text/markdown;q=0.4, text/*;q=0.5')).toBe(false)
  })
})

/** Every page.tsx under src/app as a URL path, `[x]` folders as one sample segment. */
function appPages(): string[] {
  const root = path.join(__dirname, '../../app')
  const out: string[] = []
  const walk = (dir: string, segs: string[]) => {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      if (!e.isDirectory()) {
        if (e.name === 'page.tsx') out.push('/' + segs.join('/'))
        continue
      }
      if (e.name === '__tests__' || e.name.startsWith('_')) continue
      if (e.name.startsWith('(')) walk(path.join(dir, e.name), segs)
      else walk(path.join(dir, e.name), [...segs, e.name.startsWith('[') ? 'sample-id' : e.name])
    }
  }
  walk(root, [])
  return out
}

describe('markdownFor', () => {
  it('covers every page in src/app (add a row to ROUTES for a new page)', () => {
    const pages = appPages()
    expect(pages.length).toBeGreaterThan(20)
    for (const p of pages) expect([p, isPage(p)]).toEqual([p, true])
  })

  it('has no row for a page that no longer exists', () => {
    const pages = appPages()
    for (const pattern of ROUTE_PATTERNS) {
      const sample = pattern.replace(/:[a-z]+/g, 'sample-id')
      expect([pattern, pages.includes(sample)]).toEqual([pattern, true])
    }
  })

  it('returns null for a path that is not a page', () => {
    expect(markdownFor('/nope')).toBeNull()
    expect(markdownFor('/diaries/x/nope')).toBeNull()
    expect(markdownFor('/version')).toBeNull()
  })

  it('home describes the app and links to sign-in', () => {
    const page = markdownFor('/')!
    expect(page.kind).toBe('public')
    expect(page.body).toMatch(/^---\ntitle: "Perfect Day"\n/)
    expect(page.body).toContain('# Perfect Day')
    expect(page.body).toContain('](/login)')
    expect(page.body).not.toMatch(/<[a-z]/i) // no HTML
  })

  it('/ai is public and carries every question of the page (row 95)', () => {
    const page = markdownFor('/ai')!
    expect(page.kind).toBe('public')
    expect(page.body).toMatch(/^---\ntitle: "What we do with AI · Perfect Day"\n/)
    expect(page.body).toContain('# What we do with AI')
    for (const s of AI_SECTIONS) expect(page.body).toContain(`## ${s.question}`)
    expect(page.body).toContain(`Last changed ${formatTermsDate()}`)
    expect(page.body).toContain('](https://github.com/bdsys/perfect-day/pulls?q=is%3Apr)')
    expect(page.body).toContain('](/contact)')
    expect(page.body).not.toMatch(/<[a-z]/i) // no HTML
  })

  it('/privacy is public and carries every section of the page (row 35)', () => {
    const page = markdownFor('/privacy')!
    expect(page.kind).toBe('public')
    expect(page.body).toContain('# Privacy policy')
    for (const s of PRIVACY_SECTIONS) expect(page.body).toContain(`## ${s.question}`)
    expect(page.body).toContain(`Last changed ${formatTermsDate(PRIVACY_VERSION)}`)
    expect(markdownFor('/')!.body).toContain('[Privacy policy](/privacy)')
  })

  it('/terms is public and carries every section of the page (row 35)', () => {
    const page = markdownFor('/terms')!
    expect(page.kind).toBe('public')
    expect(page.body).toContain('# Terms of service')
    for (const s of TERMS_SECTIONS) expect(page.body).toContain(`## ${s.question}`)
    expect(markdownFor('/')!.body).toContain('[Terms of service](/terms)')
  })

  it('home links to What we do with AI', () => {
    expect(markdownFor('/')!.body).toContain('[What we do with AI](/ai)')
  })

  it('says what the AI is sent, and that photos are not (build_prompt, workers/llm.py)', () => {
    const body = markdownFor('/')!.body.replace(/\s+/g, ' ')
    expect(body).toContain('The AI is never sent your photos.')
    for (const sent of ['name of the person', 'title, time, place and notes', 'names of the people invited (except anyone who had already said no)', 'weather'])
      expect(body).toContain(sent)
  })

  it.each(ROUTE_PATTERNS)('%s never says the AI writes from photos', (pattern) => {
    const { body } = markdownFor(pattern.replace(/:[a-z]+/g, 'sample-id'))!
    expect(body).not.toMatch(/weather and (your|the) photos/)
  })

  it('plans is a markdown table of the same rows the page shows', () => {
    const body = markdownFor('/plans')!.body
    expect(body).toContain('| | Free | Plus | Family |')
    expect(body).toContain('limit on photo storage')
    for (const r of PLAN_ROWS) expect(body).toContain(`| ${r.label} | ${r.values.join(' | ')} |`)
  })

  it('a fixed segment wins over a parameter', () => {
    expect(markdownFor('/diaries/new')!.body).toContain('# New diary')
    expect(markdownFor('/diaries/restore')!.body).toContain('# Restore a diary')
    expect(markdownFor('/diaries/abc')!.body).toContain('# Diary')
    expect(markdownFor('/diaries/abc/rules/new')!.body).toContain('# New rule')
  })

  it('signed-in pages say so and carry nothing else', () => {
    const page = markdownFor('/entries/123e4567-e89b-12d3-a456-426614174000')!
    expect(page.kind).toBe('signed-in')
    expect(page.body).toContain('](/login)')
    expect(page.body).not.toContain('123e4567')
  })

  it.each(['/p/secret-token-abc', '/s/secret-token-abc', '/invite/secret-token-abc'])(
    'link-only page %s never repeats its token and keeps the private-link headers',
    (p) => {
      const page = markdownFor(p)!
      expect(page.kind).toBe('private-link')
      expect(page.body).not.toContain('secret-token-abc')
      const h = markdownHeaders(page)
      expect(h['X-Robots-Tag']).toBe('noindex, nofollow')
      expect(h['Referrer-Policy']).toBe('no-referrer')
      expect(h['Cache-Control']).toBe('no-store')
    },
  )
})

describe('markdownHeaders', () => {
  it('sets the markdown type, Vary and a token estimate', () => {
    const page = markdownFor('/')!
    const h = markdownHeaders(page)
    expect(h['Content-Type']).toBe('text/markdown; charset=utf-8')
    expect(h.Vary).toBe('Accept')
    expect(Number(h['x-markdown-tokens'])).toBe(estimateTokens(page.body))
    expect(Number(h['x-markdown-tokens'])).toBeGreaterThan(0)
  })
})

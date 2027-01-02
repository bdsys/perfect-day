/**
 * Markdown for agents: content negotiation on `Accept: text/markdown` (`src/proxy.ts`).
 *
 * Browsers get HTML as always. An agent (an AI tool, a crawler) that asks for markdown gets a
 * plain-text copy of the page instead of HTML it would have to scrape. Nearly every page here
 * renders in the browser, so its HTML holds no readable text; that is why the copies are
 * written by hand below rather than converted from the HTML (which is all Cloudflare's own
 * "Markdown for Agents" setting could do).
 *
 * Privacy (design/00-vision.md, point 3): markdown never carries more than the HTML does
 * without signing in. Signed-in pages and link-only pages (/p/, /s/, /invite/) get a fixed note
 * that holds nothing from the diary or the link; the proxy never calls the API for them.
 */
import { AI_PAGE_TITLE, AI_SECTIONS, AI_TERMS_VERSION, formatTermsDate, type AiSection } from '@/lib/aiPage'
import { PLANS, PLAN_ROWS, PLANS_NOTE } from '@/lib/plans'
import { PRIVACY_PAGE_TITLE, PRIVACY_SECTIONS, PRIVACY_VERSION } from '@/lib/privacyPage'
import { TERMS_PAGE_TITLE, TERMS_SECTIONS, TERMS_VERSION } from '@/lib/termsPage'

export const MARKDOWN_TYPE = 'text/markdown; charset=utf-8'

type Range = { type: string; subtype: string; q: number }

function parseAccept(accept: string): Range[] {
  const ranges: Range[] = []
  for (const part of accept.split(',')) {
    const [media, ...params] = part.split(';').map((s) => s.trim())
    const [type, subtype] = media.toLowerCase().split('/')
    if (!type || !subtype) continue
    let q = 1
    for (const p of params) {
      const [k, v] = p.split('=').map((s) => s.trim())
      if (k?.toLowerCase() === 'q') {
        const n = Number(v)
        q = Number.isFinite(n) ? Math.min(Math.max(n, 0), 1) : 0
      }
    }
    ranges.push({ type, subtype, q })
  }
  return ranges
}

/** The q the Accept header gives `type/subtype`: the most specific range that matches it wins. */
function qualityOf(ranges: Range[], type: string, subtype: string): number {
  const exact = ranges.find((r) => r.type === type && r.subtype === subtype)
  if (exact) return exact.q
  const typeWild = ranges.find((r) => r.type === type && r.subtype === '*')
  if (typeWild) return typeWild.q
  const any = ranges.find((r) => r.type === '*' && r.subtype === '*')
  return any ? any.q : 0
}

/**
 * True when the client names `text/markdown` itself and ranks it at least as high as HTML.
 * `*\/*` or `text/*` alone never picks markdown, so browsers and plain `curl` keep getting HTML;
 * `Accept: text/markdown, text/html` (an agent that can read both) gets markdown.
 */
export function prefersMarkdown(accept: string | null | undefined): boolean {
  if (!accept) return false
  const ranges = parseAccept(accept)
  if (!ranges.some((r) => r.type === 'text' && r.subtype === 'markdown')) return false
  const md = qualityOf(ranges, 'text', 'markdown')
  return md > 0 && md >= qualityOf(ranges, 'text', 'html')
}

/** Rough token count for `x-markdown-tokens`: about four characters a token for English. */
export function estimateTokens(markdown: string): number {
  return Math.ceil(markdown.length / 4)
}

export type PageKind = 'public' | 'signed-in' | 'private-link'

export type MarkdownPage = { kind: PageKind; body: string }

type Route = { pattern: string; kind: PageKind; title: string; render?: () => string }

const DESCRIPTION =
  'An automated family diary: AI drafts entries from your calendar and the weather, and you add the photos.'

function frontmatter(title: string, description = DESCRIPTION): string {
  return `---\ntitle: ${JSON.stringify(title)}\ndescription: ${JSON.stringify(description)}\n---\n\n`
}

function home(): string {
  return `${frontmatter('Perfect Day')}# Perfect Day

Perfect Day is an automated diary, made for a parent keeping a diary of their child's life and
sharing it with a few chosen family members, privately, instead of on social media.

It reads the diary's Google Calendar and the day's weather, and an AI writes a short diary entry
from those facts. You add the photos. Every entry starts as a draft: nothing is published until
the parent publishes it, unless they set a rule to share its entries automatically, 24 hours after
a photo is added.

## How it works

1. Create a diary and connect Google Calendar.
2. Rules you set choose which calendar events become entries. Perfect Day checks the calendar
   on a schedule and writes a draft entry once an event is over.
3. Read the draft, edit it if you like, add photos, and publish it.
4. Invite family to read the diary.

## Privacy

- A diary is private: only the people the parent invites can read it.
- The AI is sent the facts it writes from: the name of the person the diary is about and how you
  are related, each event's title, time, place and notes, the names of the people invited (except
  anyone who had already said no), and the day's weather. When it rewrites an entry, it is also
  sent that entry's title and text.
- The AI is never sent your photos.
- The AI is told to use only those facts and not to invent feelings or details.
- Photos are encrypted by the app before they are stored.

## Links

- [Sign in](/login) with Google or with an email and password
- [Create an account](/register)
- [Plans](/plans)
- [What we do with AI](/ai)
- [Privacy policy](/privacy)
- [Terms of service](/terms)
`
}

function login(): string {
  return `${frontmatter('Sign in · Perfect Day')}# Sign in

Sign in to Perfect Day with Google, or with your email and password. Signing in happens in a
browser: this page is a form, with nothing else on it.

- No account? [Create one](/register).
- [What is Perfect Day?](/)
`
}

function forgot(): string {
  return `${frontmatter('Forgot password · Perfect Day')}# Forgot password

Ask for an emailed link to choose a new password. This happens in a browser: this page is a
form, with nothing else on it.

- [Sign in](/login).
- [What is Perfect Day?](/)
`
}

function register(): string {
  return `${frontmatter('Create account · Perfect Day')}# Create account

Create a Perfect Day account with Google, or with an email and a password. Sign-up
happens in a browser: this page is a form, with nothing else on it.

- Already have an account? [Sign in](/login).
- [Plans](/plans): the Free plan needs no payment.
- [What is Perfect Day?](/)
`
}

function plans(): string {
  const header = `| | ${PLANS.join(' | ')} |`
  const divider = `|---|${PLANS.map(() => '---').join('|')}|`
  const rows = PLAN_ROWS.map((r) => `| ${r.label} | ${r.values.join(' | ')} |`)
  return `${frontmatter('Plans · Perfect Day')}# Plans

${[header, divider, ...rows].join('\n')}

Each plan also has a limit on photo storage. The Plans page shows it in a browser.

${PLANS_NOTE}

- [Create an account](/register)
- [What is Perfect Day?](/)
`
}

/** A page of questions and answers, as /ai, /privacy and /terms show it. */
function answersPage(title: string, version: string, sections: AiSection[]): string {
  const body = sections.map((s) => `## ${s.question}\n\n${s.answer.join('\n\n').replace(/\n\n- /g, '\n- ')}`)
  return `${frontmatter(`${title} · Perfect Day`)}# ${title}

Last changed ${formatTermsDate(version)}

${body.join('\n\n')}
`
}

function aiPage(): string {
  return answersPage(AI_PAGE_TITLE, AI_TERMS_VERSION, AI_SECTIONS)
}

function privacyPage(): string {
  return answersPage(PRIVACY_PAGE_TITLE, PRIVACY_VERSION, PRIVACY_SECTIONS)
}

function termsPage(): string {
  return answersPage(TERMS_PAGE_TITLE, TERMS_VERSION, TERMS_SECTIONS)
}

function signedIn(title: string): string {
  return `${frontmatter(`${title} · Perfect Day`)}# ${title}

This page is part of Perfect Day's signed-in app. A diary is private to the people the parent
invited, so the page has no public content and this markdown copy holds none of it.

- [Sign in](/login) in a browser to see it.
- [What is Perfect Day?](/)
`
}

function privateLink(): string {
  return `${frontmatter('Perfect Day', 'A private link from a Perfect Day user.')}# A private Perfect Day link

This link was sent to one person, or a few. What it shows is meant for them only, so this
markdown copy holds none of it: open the link in a browser.

- [What is Perfect Day?](/)
`
}

/**
 * Every page in `src/app`, in URL form (`:x` is one path segment). A test checks that each
 * `page.tsx` has a row here, so a new page can't be left out.
 */
const ROUTES: Route[] = [
  { pattern: '/', kind: 'public', title: 'Perfect Day', render: home },
  { pattern: '/login', kind: 'public', title: 'Sign in', render: login },
  { pattern: '/register', kind: 'public', title: 'Create account', render: register },
  { pattern: '/forgot', kind: 'public', title: 'Forgot password', render: forgot },
  { pattern: '/plans', kind: 'public', title: 'Plans', render: plans },
  { pattern: '/ai', kind: 'public', title: AI_PAGE_TITLE, render: aiPage },
  { pattern: '/privacy', kind: 'public', title: PRIVACY_PAGE_TITLE, render: privacyPage },
  { pattern: '/terms', kind: 'public', title: TERMS_PAGE_TITLE, render: termsPage },

  { pattern: '/p/:token', kind: 'private-link', title: 'Private link' },
  { pattern: '/s/:token', kind: 'private-link', title: 'Private link' },
  { pattern: '/invite/:token', kind: 'private-link', title: 'Private link' },
  { pattern: '/confirm/:token', kind: 'private-link', title: 'Private link' },
  { pattern: '/reset/:token', kind: 'private-link', title: 'Private link' },
  { pattern: '/restore/:token', kind: 'private-link', title: 'Private link' },
  { pattern: '/unsubscribe', kind: 'private-link', title: 'Private link' },

  { pattern: '/diaries', kind: 'signed-in', title: 'Your diaries' },
  { pattern: '/diaries/new', kind: 'signed-in', title: 'New diary' },
  { pattern: '/diaries/restore', kind: 'signed-in', title: 'Restore a diary' },
  { pattern: '/diaries/:id', kind: 'signed-in', title: 'Diary' },
  { pattern: '/diaries/:id/calendar', kind: 'signed-in', title: 'Month view' },
  { pattern: '/diaries/:id/calendar-pick', kind: 'signed-in', title: 'Pick calendar events' },
  { pattern: '/diaries/:id/invitations', kind: 'signed-in', title: 'Invitations' },
  { pattern: '/diaries/:id/invitations/:id', kind: 'signed-in', title: 'Invitation' },
  { pattern: '/diaries/:id/photo-requests', kind: 'signed-in', title: 'Photo requests' },
  { pattern: '/diaries/:id/restore', kind: 'signed-in', title: 'Restore entries' },
  { pattern: '/diaries/:id/rules', kind: 'signed-in', title: 'Rules' },
  { pattern: '/diaries/:id/rules/new', kind: 'signed-in', title: 'New rule' },
  { pattern: '/diaries/:id/review', kind: 'signed-in', title: 'Drafts to review' },
  { pattern: '/diaries/:id/settings', kind: 'signed-in', title: 'Diary settings' },
  { pattern: '/diaries/:id/sharing', kind: 'signed-in', title: 'Sharing' },
  { pattern: '/diaries/:id/wish-lists', kind: 'signed-in', title: 'Wish lists' },
  { pattern: '/diaries/:id/wish-lists/:id', kind: 'signed-in', title: 'Wish list' },
  { pattern: '/entries/:id', kind: 'signed-in', title: 'Entry' },
  { pattern: '/feed', kind: 'signed-in', title: 'Feed' },
  { pattern: '/export', kind: 'signed-in', title: 'Download my data' },
  { pattern: '/google-photos/open', kind: 'signed-in', title: 'Google Photos' },
  { pattern: '/contact', kind: 'signed-in', title: 'Contact the developers' },
  { pattern: '/photo-inbox', kind: 'signed-in', title: 'Photo inbox' },
  { pattern: '/photos', kind: 'signed-in', title: 'Photos' },
  { pattern: '/photos/deleted', kind: 'signed-in', title: 'Recently deleted photos' },
  { pattern: '/profile', kind: 'signed-in', title: 'Profile' },
  { pattern: '/profile/special-days', kind: 'signed-in', title: 'Special days' },
  { pattern: '/profile/friends', kind: 'signed-in', title: 'Friends and family' },
  { pattern: '/rules/:id', kind: 'signed-in', title: 'Edit rule' },
]

export const ROUTE_PATTERNS = ROUTES.map((r) => r.pattern)

function matches(pattern: string, pathname: string): boolean {
  const want = pattern.split('/').filter(Boolean)
  const got = pathname.split('/').filter(Boolean)
  if (want.length !== got.length) return false
  return want.every((seg, i) => (seg.startsWith(':') ? got[i].length > 0 : seg === got[i]))
}

function findRoute(pathname: string): Route | undefined {
  // A fixed segment beats a parameter: /diaries/new is "New diary", not the diary "new".
  const hits = ROUTES.filter((r) => matches(r.pattern, pathname))
  return hits.sort((a, b) => a.pattern.split(':').length - b.pattern.split(':').length)[0]
}

/** True when `pathname` is one of the app's pages (and so may be negotiated). */
export function isPage(pathname: string): boolean {
  return findRoute(pathname) !== undefined
}

/** The markdown copy of a page, or null for a path that is not a page here (Next answers it). */
export function markdownFor(pathname: string): MarkdownPage | null {
  const route = findRoute(pathname)
  if (!route) return null
  if (route.kind === 'private-link') return { kind: route.kind, body: privateLink() }
  if (route.kind === 'signed-in') return { kind: route.kind, body: signedIn(route.title) }
  return { kind: route.kind, body: route.render!() }
}

/**
 * Headers for a markdown answer. `no-store`: the HTML of a page can't say `Vary: Accept` (Next
 * sets its own Vary on pages), so a cache that kept the markdown might give it to a browser.
 * Link-only pages also keep next.config.js's private-link headers.
 */
export function markdownHeaders(page: MarkdownPage): Record<string, string> {
  const headers: Record<string, string> = {
    'Content-Type': MARKDOWN_TYPE,
    Vary: 'Accept',
    'Cache-Control': 'no-store',
    'x-markdown-tokens': String(estimateTokens(page.body)),
  }
  if (page.kind === 'private-link') {
    headers['X-Robots-Tag'] = 'noindex, nofollow'
    headers['Referrer-Policy'] = 'no-referrer'
  }
  return headers
}

import fs from 'fs'
import path from 'path'
import { renderToStaticMarkup } from 'react-dom/server'
import RootLayout from '../layout'
import { THEME_SCRIPT } from '@/lib/themeScript'
import { SIGNED_IN_MARK_SCRIPT } from '@/lib/signedInMark'

jest.mock('../globals.css', () => ({}))
jest.mock('@/lib/auth-context', () => ({
  AuthProvider: ({ children, footer }: { children: React.ReactNode; footer?: React.ReactNode }) => (
    <div data-auth="">
      {children}
      {footer}
    </div>
  ),
  useAuth: () => ({ user: null, loading: false }),
}))

it('sets the theme in the head, before anything is drawn', () => {
  const html = renderToStaticMarkup(<RootLayout><p>page</p></RootLayout>)
  const head = html.slice(html.indexOf('<head>'), html.indexOf('</head>'))
  expect(head).toContain(`<script>${THEME_SCRIPT}</script>`)
  expect(html.indexOf(THEME_SCRIPT)).toBeLessThan(html.indexOf('<body>'))
})

it('marks a browser someone was signed in on in the head too, so / never flashes the public page', () => {
  const html = renderToStaticMarkup(<RootLayout><p>page</p></RootLayout>)
  expect(html.slice(html.indexOf('<head>'), html.indexOf('</head>'))).toContain(`<script>${SIGNED_IN_MARK_SCRIPT}</script>`)
})

// The root layout wraps every page, /p/{token} among them, whose URL is the secret.
// Google's sign-in script would see that URL, so only the sign-in button loads it.
it('the root layout loads no third-party script', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'layout.tsx'), 'utf8')
  expect(src).not.toContain('accounts.google.com')
  expect(src).not.toContain('next/script')
})

// Row 87: every page, signed in or not, the link-only guest pages among them.
it('every page carries the footer', () => {
  const html = renderToStaticMarkup(<RootLayout><p>page</p></RootLayout>)
  expect(html).toContain('Made in Everett, Washington by curious and rambunctious people')
  expect(html.indexOf('<p>page</p>')).toBeLessThan(html.indexOf('Made in Everett'))
})

// Row 111: the footer's "Contact the developers" reads who is signed in, so the footer must
// sit inside the sign-in provider; outside it, the link would never show.
it('the footer is inside the sign-in provider', () => {
  const html = renderToStaticMarkup(<RootLayout><p>page</p></RootLayout>)
  const inside = html.slice(html.indexOf('<div data-auth="">'), html.lastIndexOf('</div>'))
  expect(inside).toContain('Made in Everett, Washington')
})

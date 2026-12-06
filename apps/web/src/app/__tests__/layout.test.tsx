import fs from 'fs'
import path from 'path'
import { renderToStaticMarkup } from 'react-dom/server'
import RootLayout from '../layout'
import { THEME_SCRIPT } from '@/lib/themeScript'

jest.mock('../globals.css', () => ({}))
jest.mock('@/lib/auth-context', () => ({ AuthProvider: ({ children }: { children: React.ReactNode }) => children }))

it('sets the theme in the head, before anything is drawn', () => {
  const html = renderToStaticMarkup(<RootLayout><p>page</p></RootLayout>)
  const head = html.slice(html.indexOf('<head>'), html.indexOf('</head>'))
  expect(head).toContain(`<script>${THEME_SCRIPT}</script>`)
  expect(html.indexOf(THEME_SCRIPT)).toBeLessThan(html.indexOf('<body>'))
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

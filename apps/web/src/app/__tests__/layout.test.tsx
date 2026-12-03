import { renderToStaticMarkup } from 'react-dom/server'
import RootLayout from '../layout'
import { THEME_SCRIPT } from '@/lib/theme'

jest.mock('../globals.css', () => ({}))
jest.mock('@/lib/auth-context', () => ({ AuthProvider: ({ children }: { children: React.ReactNode }) => children }))

it('sets the theme in the head, before anything is drawn', () => {
  const html = renderToStaticMarkup(<RootLayout><p>page</p></RootLayout>)
  const head = html.slice(html.indexOf('<head>'), html.indexOf('</head>'))
  expect(head).toContain(`<script>${THEME_SCRIPT}</script>`)
  expect(html.indexOf(THEME_SCRIPT)).toBeLessThan(html.indexOf('<body>'))
})

it('loads no script from elsewhere', () => {
  expect(renderToStaticMarkup(<RootLayout><p>page</p></RootLayout>)).not.toMatch(/<script[^>]+src=/)
})

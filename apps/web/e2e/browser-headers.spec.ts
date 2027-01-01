import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import { test, expect } from '@playwright/test'

// Row 160: what the built site tells browsers to refuse. Next adds these in next.config.js; only
// a real server shows that they reach every kind of answer. Not its own redirects: those get
// none, and a browser applies the rules to the page it ends on.
const KINDS: Array<{ what: string; path: string; status: number; accept?: string }> = [
  { what: 'the home page', path: '/', status: 200 },
  { what: 'sign-in', path: '/login', status: 200 },
  { what: 'a signed-in page', path: '/profile', status: 200 },
  { what: 'a party or wish list link', path: '/p/not-a-real-token-e2e', status: 200 },
  { what: 'a sent photos link', path: '/s/not-a-real-token-e2e', status: 200 },
  { what: 'an emailed link', path: '/reset/not-a-real-token-e2e', status: 200 },
  { what: 'markdown for an agent', path: '/', status: 200, accept: 'text/markdown' },
  { what: 'an address that does not exist', path: '/no-such-page-e2e', status: 404 },
  { what: 'the phone notices worker', path: '/sw.js', status: 200 },
  { what: 'an icon', path: '/icon.svg', status: 200 },
]

for (const { what, path, status, accept } of KINDS) {
  test(`${what} may not be framed or have its type guessed`, async ({ request }) => {
    const r = await request.get(path, { maxRedirects: 0, headers: accept ? { Accept: accept } : {} })
    expect(r.status()).toBe(status)
    expect(r.headers()).toMatchObject({
      'x-frame-options': 'DENY',
      'content-security-policy': "frame-ancestors 'none'",
      'x-content-type-options': 'nosniff',
    })
  })
}

test('a private link keeps its own three headers too', async ({ request }) => {
  const r = await request.get('/p/not-a-real-token-e2e')
  expect(r.headers()).toMatchObject({
    'x-robots-tag': 'noindex, nofollow',
    'referrer-policy': 'no-referrer',
    'x-content-type-options': 'nosniff',
  })
  expect(r.headers()['cache-control']).toContain('no-store')
})

test('another site cannot show our page inside its own', async ({ page, baseURL }) => {
  // A real second site on a free port: Chrome blocks a frame in a made-up answer (page.route)
  // for a reason of its own, whatever our headers say.
  const other = createServer((_, res) => {
    res.setHeader('content-type', 'text/html')
    res.end(`<h1>Other site</h1><iframe src="${baseURL}/login"></iframe>`)
  })
  await new Promise<void>((ready) => other.listen(0, '127.0.0.1', ready))
  try {
    // The browser's own reason, so that a frame that is empty for another cause does not pass.
    const refused = page.waitForEvent('console', {
      predicate: (m) => m.type() === 'error' && m.text().includes('frame-ancestors'),
      timeout: 15_000,
    })
    await page.goto(`http://127.0.0.1:${(other.address() as AddressInfo).port}/`)
    await refused
    await expect(page.frameLocator('iframe').getByRole('heading', { name: 'Sign in' })).toHaveCount(0)
  } finally {
    other.close()
  }
})

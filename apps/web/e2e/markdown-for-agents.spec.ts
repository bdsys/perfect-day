import { test, expect } from '@playwright/test'

// Tracker row 101: an agent asking for markdown gets it from the built image; a browser gets HTML.
test('Accept: text/markdown gets markdown, a browser still gets HTML', async ({ page, request }) => {
  const md = await request.get('/', { headers: { Accept: 'text/markdown, text/html;q=0.9' } })
  expect(md.status()).toBe(200)
  expect(md.headers()['content-type']).toBe('text/markdown; charset=utf-8')
  expect(md.headers()['vary']).toContain('Accept')
  expect(md.headers()['cache-control']).toBe('no-store')
  expect(Number(md.headers()['x-markdown-tokens'])).toBeGreaterThan(0)
  expect(await md.text()).toContain('# Perfect Day')

  const link = await request.get('/p/not-a-real-token-e2e', { headers: { Accept: 'text/markdown' } })
  expect(link.headers()['content-type']).toBe('text/markdown; charset=utf-8')
  expect(link.headers()['x-robots-tag']).toContain('noindex')
  expect(await link.text()).not.toContain('not-a-real-token-e2e')

  const html = await request.get('/login')
  expect(html.headers()['content-type']).toContain('text/html')

  await page.goto('/login')
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
})

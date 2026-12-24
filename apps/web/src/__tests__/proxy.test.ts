/** @jest-environment node */
import { NextRequest } from 'next/server'
import { config, proxy } from '@/proxy'

function call(pathname: string, accept?: string, method = 'GET') {
  const headers: Record<string, string> = accept === undefined ? {} : { accept }
  return proxy(new NextRequest(`http://localhost:3000${pathname}`, { method, headers }))
}

describe('proxy: markdown for agents', () => {
  it('answers Accept: text/markdown with markdown', async () => {
    const res = call('/', 'text/markdown')
    expect(res.status).toBe(200)
    expect(res.headers.get('content-type')).toBe('text/markdown; charset=utf-8')
    expect(res.headers.get('vary')).toBe('Accept')
    expect(Number(res.headers.get('x-markdown-tokens'))).toBeGreaterThan(0)
    expect(await res.text()).toContain('# Perfect Day')
  })

  it('HEAD gets the headers and no body', async () => {
    const res = call('/plans', 'text/markdown', 'HEAD')
    expect(res.headers.get('content-type')).toBe('text/markdown; charset=utf-8')
    expect(await res.text()).toBe('')
  })

  it('a browser goes on to Next', () => {
    const res = call('/', 'text/html,application/xhtml+xml,*/*;q=0.8')
    expect(res.headers.get('x-middleware-next')).toBe('1')
    expect(res.headers.get('content-type')).toBeNull()
  })

  it('no Accept header goes on to Next', () => {
    expect(call('/login').headers.get('x-middleware-next')).toBe('1')
  })

  it('a path that is not a page goes on to Next untouched, even asking for markdown', () => {
    const res = call('/no-such-page', 'text/markdown')
    expect(res.headers.get('x-middleware-next')).toBe('1')
    expect(res.headers.get('content-type')).toBeNull()
  })

  it('POST goes on to Next (server actions)', () => {
    expect(call('/login', 'text/markdown', 'POST').headers.get('x-middleware-next')).toBe('1')
  })

  it('link-only pages answer with no token and the private-link headers', async () => {
    const res = call('/p/abcdefghijklmnop', 'text/markdown')
    expect(res.headers.get('x-robots-tag')).toBe('noindex, nofollow')
    expect(res.headers.get('cache-control')).toBe('no-store')
    expect(await res.text()).not.toContain('abcdefghijklmnop')
  })

  it('the matcher leaves Next files and route handlers alone', () => {
    const re = new RegExp(`^${config.matcher[0]}$`)
    for (const p of ['/', '/login', '/diaries/abc', '/p/tok']) expect([p, re.test(p)]).toEqual([p, true])
    for (const p of ['/_next/static/x.js', '/version', '/healthz', '/apple-icon.png', '/favicon.ico', '/icon-192.png', '/manifest.webmanifest', '/sw.js'])
      expect([p, re.test(p)]).toEqual([p, false])
  })
})

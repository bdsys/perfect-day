// eslint-disable-next-line @typescript-eslint/no-require-imports
const config = require('../../../../next.config.js')

describe('next.config headers', () => {
  it('cover /p/ with the three privacy headers', async () => {
    const rules = await config.headers()
    const rule = rules.find((r: { source: string }) => r.source === '/p/:path*')
    expect(rule).toBeDefined()
    const h = Object.fromEntries(rule.headers.map((x: { key: string; value: string }) => [x.key, x.value]))
    expect(h).toEqual({
      'X-Robots-Tag': 'noindex, nofollow',
      'Referrer-Policy': 'no-referrer',
      'Cache-Control': 'no-store',
    })
  })
})

describe('next.config headers for sent photos (row 72)', () => {
  it('keeps /s/ links out of search, referrers and caches', async () => {
    const rules: Array<{ source: string; headers: Array<{ key: string; value: string }> }> = await config.headers()
    const rule = rules.find((r) => r.source === '/s/:path*')
    expect(rule).toBeDefined()
    const byKey = Object.fromEntries(rule!.headers.map((h) => [h.key, h.value]))
    expect(byKey).toEqual({
      'X-Robots-Tag': 'noindex, nofollow',
      'Referrer-Policy': 'no-referrer',
      'Cache-Control': 'no-store',
    })
  })
})

describe('next.config headers for invitation links (row 81)', () => {
  it('keeps /invite/ links out of search, referrers and caches', async () => {
    const rules: Array<{ source: string; headers: Array<{ key: string; value: string }> }> = await config.headers()
    const rule = rules.find((r) => r.source === '/invite/:path*')
    expect(rule).toBeDefined()
    const byKey = Object.fromEntries(rule!.headers.map((h) => [h.key, h.value]))
    expect(byKey).toEqual({
      'X-Robots-Tag': 'noindex, nofollow',
      'Referrer-Policy': 'no-referrer',
      'Cache-Control': 'no-store',
    })
  })
})

describe('next.config headers for emailed links (rows 127, 49)', () => {
  it.each(['/confirm/:path*', '/reset/:path*', '/restore/:path*'])('keeps %s out of search, referrers and caches', async (source) => {
    const rules: Array<{ source: string; headers: Array<{ key: string; value: string }> }> = await config.headers()
    const rule = rules.find((r) => r.source === source)
    expect(rule).toBeDefined()
    expect(Object.fromEntries(rule!.headers.map((h) => [h.key, h.value]))).toEqual({
      'X-Robots-Tag': 'noindex, nofollow',
      'Referrer-Policy': 'no-referrer',
      'Cache-Control': 'no-store',
    })
  })
})

describe('next.config redirects (row 126)', () => {
  it('sends the two old photo pages to the photo inbox', async () => {
    const rules = await config.redirects()
    expect(rules).toEqual([
      { source: '/shared', destination: '/photo-inbox', permanent: false },
      { source: '/diaries/:diaryId/guest-photos', destination: '/photo-inbox?diary=:diaryId', permanent: false },
    ])
  })
})

describe('next.config browser protections (row 160)', () => {
  it('covers every address: no framing by any site, no guessing of file types', async () => {
    const rules: Array<{ source: string; headers: Array<{ key: string; value: string }> }> = await config.headers()
    const rule = rules.find((r) => r.source === '/:path*')
    expect(rule).toBeDefined()
    expect(Object.fromEntries(rule!.headers.map((h) => [h.key, h.value]))).toEqual({
      'X-Frame-Options': 'DENY',
      'Content-Security-Policy': "frame-ancestors 'none'",
      'X-Content-Type-Options': 'nosniff',
    })
  })
})

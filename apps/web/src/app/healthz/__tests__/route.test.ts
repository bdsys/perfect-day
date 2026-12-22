/** @jest-environment node */
import { GET } from '@/app/healthz/route'

describe('/healthz', () => {
  it('answers 200, uncached: the admin panel’s "web answers" probe (row 81)', async () => {
    const res = GET()
    expect(res.status).toBe(200)
    expect(res.headers.get('cache-control')).toBe('no-store')
    expect(await res.text()).toBe('ok')
  })
})

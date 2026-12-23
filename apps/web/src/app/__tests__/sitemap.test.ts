import fs from 'fs'
import path from 'path'
import robots from '../robots'
import sitemap from '../sitemap'
import { PUBLIC_PAGES, SITE_URL } from '@/lib/site'

const APP_DIR = path.join(__dirname, '..')

describe('sitemap.xml', () => {
  it('lists each public page once, as an absolute https URL on the site', () => {
    const urls = sitemap().map(e => e.url)
    expect(urls).toEqual([
      'https://perfectday.andrewlass.com/',
      'https://perfectday.andrewlass.com/login',
      'https://perfectday.andrewlass.com/register',
      'https://perfectday.andrewlass.com/plans',
      'https://perfectday.andrewlass.com/ai',
      'https://perfectday.andrewlass.com/privacy',
      'https://perfectday.andrewlass.com/terms',
    ])
    expect(new Set(urls).size).toBe(urls.length)
  })

  it('lists only pages that still exist', () => {
    for (const { path: p } of PUBLIC_PAGES) {
      const page = path.join(APP_DIR, p, 'page.tsx')
      expect({ path: p, exists: fs.existsSync(page) }).toEqual({ path: p, exists: true })
    }
  })

  it('never lists secret links or signed-in pages', () => {
    for (const { url } of sitemap()) {
      const p = new URL(url).pathname
      expect(p).not.toMatch(/^\/(p|s|invite|diaries|entries|photos|profile|shared|rules|google-photos)(\/|$)/)
    }
  })
})

describe('robots.txt', () => {
  it('names the sitemap and lets crawlers in', () => {
    const r = robots()
    expect(r.sitemap).toBe(`${SITE_URL}/sitemap.xml`)
    expect(r.sitemap).toBe('https://perfectday.andrewlass.com/sitemap.xml')
    expect(r.rules).toEqual({ userAgent: '*', allow: '/' })
  })
})

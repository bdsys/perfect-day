import type { MetadataRoute } from 'next'
import { SITE_URL } from '@/lib/site'

// Served at /robots.txt. /p/ and /s/ are not disallowed on purpose: a crawler that never
// fetches them never sees their noindex header (next.config.js), and could still list a
// leaked link by its URL alone.
export default function robots(): MetadataRoute.Robots {
  return {
    rules: { userAgent: '*', allow: '/' },
    sitemap: `${SITE_URL}/sitemap.xml`,
  }
}

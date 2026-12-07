import type { MetadataRoute } from 'next'
import { PUBLIC_PAGES, SITE_URL } from '@/lib/site'

// Served at /sitemap.xml (https://www.sitemaps.org/protocol.html). What it lists, and why
// no diary content is in it: src/lib/site.ts.
export default function sitemap(): MetadataRoute.Sitemap {
  return PUBLIC_PAGES.map(({ path, priority }) => ({
    url: path === '/' ? `${SITE_URL}/` : `${SITE_URL}${path}`,
    changeFrequency: 'monthly',
    priority,
  }))
}

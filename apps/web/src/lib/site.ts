/**
 * The web app's public origin and the pages search engines may list (sitemap.xml, robots.txt).
 *
 * The hostname is fixed in the same places as the edge (deploy/caddy/Caddyfile.tmpl,
 * scripts/nuc/15-update-config.sh); change them together.
 */
export const SITE_URL = 'https://perfectday.andrewlass.com'

/**
 * Every page anyone can open without signing in and that is meant to be found.
 *
 * Nothing a diary holds is ever listed: entries, published or not, are only for the
 * people a diary is shared with, and /p/ and /s/ links are secret (noindex, no-store).
 * So publishing or removing an entry never changes the sitemap; adding or removing one
 * of these pages does. sitemap.test.ts checks each still exists.
 */
export const PUBLIC_PAGES: { path: string; priority: number }[] = [
  { path: '/', priority: 1 },
  { path: '/login', priority: 0.8 },
  { path: '/register', priority: 0.8 },
  { path: '/plans', priority: 0.6 },
  { path: '/ai', priority: 0.7 },
  { path: '/privacy', priority: 0.5 },
  { path: '/terms', priority: 0.5 },
]

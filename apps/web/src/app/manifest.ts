import type { MetadataRoute } from 'next'

/**
 * Lets a phone keep Perfect Day on its Home Screen, where an iPhone allows notices
 * (docs/superpowers/specs/2026-12-22-phone-notices-design.md). Icons: `npm run icons`.
 */
export default function manifest(): MetadataRoute.Manifest {
  return {
    id: '/',
    name: 'Perfect Day',
    short_name: 'Perfect Day',
    start_url: '/',
    scope: '/',
    display: 'standalone',
    background_color: '#fafaf8',
    theme_color: '#fafaf8',
    icons: [
      { src: '/icon-192.png', sizes: '192x192', type: 'image/png' },
      { src: '/icon-512.png', sizes: '512x512', type: 'image/png' },
      { src: '/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
    ],
  }
}

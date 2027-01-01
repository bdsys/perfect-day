/** @type {import('next').NextConfig} */
const nextConfig = {
  output: 'standalone',
  experimental: {
    serverActions: {
      allowedOrigins: ['localhost:3000'],
    },
  },
  // Pages with a secret in the address (/p/: invitations, wish lists, asking for photos;
  // /s/: sent photos, row 72; /invite/: diary invitations; /confirm/, /reset/ and
  // /restore/: emailed links; /unsubscribe: round-up link): no indexing, no referrer leak of the secret, no
  // caching. Cloudflare's Web Analytics rule (deploy/cloudflare.md) covers the path ones too,
  // all but /unsubscribe, whose secret is in the query string.
  async headers() {
    const privateLink = [
      { key: 'X-Robots-Tag', value: 'noindex, nofollow' },
      { key: 'Referrer-Policy', value: 'no-referrer' },
      { key: 'Cache-Control', value: 'no-store' },
    ]
    // Row 160, every address: no other site may show it inside its own page (the same rule
    // twice, for browsers that know frame-ancestors and older ones), and nobody guesses its
    // file type. The API says the same: apps/api/app/middleware/browser_headers.py.
    const everywhere = [
      { key: 'X-Frame-Options', value: 'DENY' },
      { key: 'Content-Security-Policy', value: "frame-ancestors 'none'" },
      { key: 'X-Content-Type-Options', value: 'nosniff' },
    ]
    return [
      { source: '/:path*', headers: everywhere },
      { source: '/p/:path*', headers: privateLink },
      { source: '/s/:path*', headers: privateLink },
      // Row 81: invitation links carry a secret.
      { source: '/invite/:path*', headers: privateLink },
      // Row 127: emailed links carry a secret token in the address.
      { source: '/confirm/:path*', headers: privateLink },
      { source: '/reset/:path*', headers: privateLink },
      { source: '/restore/:path*', headers: privateLink },
      { source: '/unsubscribe', headers: privateLink },
      // Phone notices' service worker: neither Cloudflare nor a browser may keep an old one.
      { source: '/sw.js', headers: [{ key: 'Cache-Control', value: 'no-store' }] },
    ]
  },
  // Row 126: one photo inbox instead of two pages. The old addresses may be bookmarked or in a
  // message. Temporary (307), so no browser remembers them for good. The rest of a query
  // (?got=&of=) is kept.
  async redirects() {
    return [
      { source: '/shared', destination: '/photo-inbox', permanent: false },
      {
        source: '/diaries/:diaryId/guest-photos',
        destination: '/photo-inbox?diary=:diaryId',
        permanent: false,
      },
    ]
  },
}

module.exports = nextConfig

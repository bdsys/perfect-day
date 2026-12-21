/** @type {import('next').NextConfig} */
const nextConfig = {
  output: 'standalone',
  experimental: {
    serverActions: {
      allowedOrigins: ['localhost:3000'],
    },
  },
  // Link-only pages (/p/: invitations, wish lists, asking for photos; /s/: sent photos, row 72):
  // no indexing, no referrer leak of the secret link, no caching.
  async headers() {
    const privateLink = [
      { key: 'X-Robots-Tag', value: 'noindex, nofollow' },
      { key: 'Referrer-Policy', value: 'no-referrer' },
      { key: 'Cache-Control', value: 'no-store' },
    ]
    return [
      { source: '/p/:path*', headers: privateLink },
      { source: '/s/:path*', headers: privateLink },
      // Row 81: invitation links carry a secret.
      { source: '/invite/:path*', headers: privateLink },
      // Row 127: emailed links carry a secret token in the address.
      { source: '/confirm/:path*', headers: privateLink },
      { source: '/reset/:path*', headers: privateLink },
      { source: '/unsubscribe', headers: privateLink },
    ]
  },
}

module.exports = nextConfig

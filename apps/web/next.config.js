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
    return [
      { source: '/p/:path*', headers: privateLink },
      { source: '/s/:path*', headers: privateLink },
      // Row 81: invitation links carry a secret.
      { source: '/invite/:path*', headers: privateLink },
      // Row 127: emailed links carry a secret token in the address.
      { source: '/confirm/:path*', headers: privateLink },
      { source: '/reset/:path*', headers: privateLink },
      { source: '/restore/:path*', headers: privateLink },
      { source: '/unsubscribe', headers: privateLink },
    ]
  },
}

module.exports = nextConfig

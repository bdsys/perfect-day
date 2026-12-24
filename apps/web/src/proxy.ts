import { NextResponse, type NextRequest } from 'next/server'
import { isPage, markdownFor, markdownHeaders, prefersMarkdown } from '@/lib/agentMarkdown'

/**
 * Markdown for agents (`lib/agentMarkdown.ts`): a page asked for with `Accept: text/markdown`
 * is answered here, as markdown; anything else goes on to Next as before.
 *
 * Only the markdown says `Vary: Accept`: Next replaces the Vary of a page's HTML with its own,
 * whatever the proxy or next.config.js set. The markdown is `no-store`, so no cache can hand it
 * to a browser; at worst a cache hands an agent the HTML.
 */
export function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl
  if ((request.method !== 'GET' && request.method !== 'HEAD') || !isPage(pathname)) {
    return NextResponse.next()
  }
  if (prefersMarkdown(request.headers.get('accept'))) {
    const page = markdownFor(pathname)!
    const body = request.method === 'HEAD' ? null : page.body
    return new NextResponse(body, { status: 200, headers: markdownHeaders(page) })
  }
  return NextResponse.next()
}

export const config = {
  // Pages only: not Next's own files, the icons, the service worker, or route handlers such as /version and
  // /healthz (whose request must stay one untraced span: lib/telemetryConfig.ts).
  matcher: ['/((?!_next/|api/|version$|healthz$|favicon\\.ico$|apple-icon\\.png$|icon[.-]|manifest\\.webmanifest$|sw\\.js$).*)'],
}

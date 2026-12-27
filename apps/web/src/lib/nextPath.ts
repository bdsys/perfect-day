import { navigateTo, replaceLocation } from './navigate'

const BASE = 'http://x.invalid'

/** Picks the Feed or the diaries, by who is signed in (app/page.tsx). */
export const HOME = '/'

/** An invite: the only place a confirm email may send someone back to (row 127). */
export const INVITE_PATH = /^\/invite\/[A-Za-z0-9_-]+$/

/** Where to go after sign-in: the `next` value only if it stays on this site. */
export function safeNext(raw: string | null): string {
  if (!raw || !raw.startsWith('/')) return HOME
  // Control characters (URL parsing drops tab/LF/CR) and backslashes can hide a host.
  if (/[\u0000- \u007f\\]/.test(raw)) return HOME
  try {
    const url = new URL(raw, BASE)
    if (url.origin !== BASE) return HOME
    const out = url.pathname + url.search + url.hash
    // Dot segments can normalise to //host, which the router treats as external.
    return /^\/(?!\/)/.test(out) ? out : HOME
  } catch {
    return HOME
  }
}

/**
 * Pages with a secret in the address. Cloudflare's Web Analytics beacon is kept off them at the
 * edge (deploy/cloudflare.md), so the app must reach them by a full page load: a client-side
 * navigation would let the beacon already running on the sign-in page report the secret path.
 */
export const SECRET_PATH = /^\/(p|s|invite|confirm|reset|restore)\//

/**
 * Goes to `next` after sign-in. A secret page gets a full page load; anything else stays in the
 * router. `replace` leaves no history entry (already signed in on arrival).
 */
export function goNext(
  next: string,
  router: { push: (url: string) => void; replace: (url: string) => void },
  replace = false,
): void {
  if (SECRET_PATH.test(next)) {
    if (replace) replaceLocation(next)
    else navigateTo(next)
  } else if (replace) router.replace(next)
  else router.push(next)
}

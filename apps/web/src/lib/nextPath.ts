const BASE = 'http://x.invalid'

/** Picks the Feed or the diaries, by who is signed in (app/page.tsx). */
export const HOME = '/'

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

// On its own: the root layout runs on the server and can't import hooks.

/** "1" in a browser where someone was signed in the last time / was opened. Says nothing about who. */
export const SIGNED_IN_KEY = 'pd-signed-in'
/** On <html>: hides the public home page (globals.css) until we know whether they still are. */
export const SIGNED_IN_ATTR = 'data-signed-in'

/** Runs in the page head, before anything is drawn, so / never flashes the public page at someone signed in. */
export const SIGNED_IN_MARK_SCRIPT = `(function(){try{if(localStorage.getItem('${SIGNED_IN_KEY}')==='1')document.documentElement.setAttribute('${SIGNED_IN_ATTR}','')}catch(e){}})()`

export function markSignedIn(signedIn: boolean): void {
  if (!signedIn) document.documentElement.removeAttribute(SIGNED_IN_ATTR)
  try {
    if (signedIn) localStorage.setItem(SIGNED_IN_KEY, '1')
    else localStorage.removeItem(SIGNED_IN_KEY)
  } catch {
    // storage blocked: the public page may show for a moment
  }
}

/** Whether someone was signed in here the last time / was opened. */
export function wasSignedIn(): boolean {
  try {
    return localStorage.getItem(SIGNED_IN_KEY) === '1'
  } catch {
    return false
  }
}

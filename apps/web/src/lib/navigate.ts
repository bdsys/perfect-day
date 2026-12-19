/** Full-page navigation (kept in one place so tests can replace it). */
export function navigateTo(url: string): void {
  window.location.assign(url)
}

/** Replace the current page, leaving no history entry to come Back to (kept here so tests can replace it). */
export function replaceLocation(url: string): void {
  window.location.replace(url)
}

/**
 * Go to an address and load it, also when it is the page already shown: a change of
 * #anchor alone would load nothing.
 */
export function openAt(url: string): void {
  const samePage = new URL(url, window.location.href).pathname === window.location.pathname
  window.location.assign(url)
  if (samePage) window.location.reload()
}

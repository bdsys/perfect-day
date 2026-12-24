// Shows phone notices ("A new entry from Dad"), and nothing else. It must never handle
// `fetch` or touch `caches`: no private page or photo may be left on someone's phone.
// docs/superpowers/specs/2026-12-22-phone-notices-design.md
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()))

self.addEventListener('push', (event) => {
  let title
  try {
    title = event.data.json().title
  } catch {
    // Browsers want something shown for every push, readable or not.
  }
  if (typeof title !== 'string' || !title) title = 'A new entry on Perfect Day'
  // The same words again replace the old notice, and buzz again.
  const options = { icon: '/icon-192.png', tag: title, renotify: true }
  event.waitUntil(self.registration.showNotification(title, options))
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  event.waitUntil(openFeed())
})

/** The Feed, in a window already on it if there is one. Never moves another page: someone may be writing there. */
async function openFeed() {
  const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
  const feed = windows.find((w) => new URL(w.url).pathname === '/feed')
  return feed ? feed.focus() : self.clients.openWindow('/feed')
}

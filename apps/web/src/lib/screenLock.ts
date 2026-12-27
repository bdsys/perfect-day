/**
 * Keeps the screen on while something needs it (Screen Wake Lock), so a phone doesn't lock
 * in the middle of a batch of photos. Silent where the browser has no such thing or says no
 * (low battery): nothing depends on it.
 *
 * The browser drops the lock whenever the page is hidden; call `onVisible` when it is back.
 */
export function createScreenLock() {
  let wanted = false
  let asking = false
  let lock: WakeLockSentinel | null = null

  async function take() {
    if (!wanted || asking || (lock && !lock.released)) return
    if (!('wakeLock' in navigator) || document.visibilityState !== 'visible') return
    asking = true
    try {
      lock = await navigator.wakeLock.request('screen')
    } catch {
      lock = null
    } finally {
      asking = false
    }
    if (!wanted) letGo()
  }

  function letGo() {
    const held = lock
    lock = null
    held?.release().catch(() => {})
  }

  return {
    want(on: boolean) {
      if (on === wanted) return
      wanted = on
      if (on) void take()
      else letGo()
    },
    onVisible() {
      void take()
    },
  }
}

/**
 * Thumbnails take turns. The server is one process on a small machine: asked for 150 at
 * once it answers them all late, and everything else on the page with them. A few at a
 * time come back as fast overall, the first ones at once.
 */
export const MAX_PARALLEL_THUMBS = 6

const waiting: (() => Promise<unknown>)[] = []
let running = 0

function next() {
  while (running < MAX_PARALLEL_THUMBS) {
    const load = waiting.shift()
    if (!load) return
    running++
    void load().finally(() => {
      running--
      next()
    })
  }
}

/**
 * Run `load` when its turn comes. The returned function gives the turn up, so a picture
 * scrolled past, or on a page already left, is never asked for; once it has started it
 * does nothing. `load` must not reject.
 */
export function takeTurn(load: () => Promise<unknown>): () => void {
  waiting.push(load)
  next()
  return () => {
    const at = waiting.indexOf(load)
    if (at >= 0) waiting.splice(at, 1)
  }
}

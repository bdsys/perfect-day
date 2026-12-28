import { useSyncExternalStore } from 'react'

/**
 * Pictures load only when they are near the screen, so a page printed right away had only the
 * ones scrolled to. Ctrl+P (Cmd+P) now waits for the rest. Printing from the browser's menu
 * can't be made to wait: it only starts them loading, so a second try has them all.
 */

/** Printing goes ahead without the pictures that take longer than this. */
export const PRINT_WAIT_MS = 15_000

let wanted = false
let waiting = false
const listeners = new Set<() => void>()

function setWanted(now: boolean) {
  wanted = now
  listeners.forEach((l) => l())
}

/** PhotoThumbnail's box, until its picture is here or has failed. */
const stillLoading = () => document.querySelector('[data-picture][aria-busy="true"]') !== null
/** Its picture is here, but the browser hasn't drawn it yet. */
const stillDrawing = () => [...document.images].some((i) => i.src.startsWith('blob:') && !i.complete)

async function printWhenReady() {
  waiting = true
  setWanted(true)
  const page = window.location.pathname
  const end = Date.now() + PRINT_WAIT_MS
  do await new Promise((r) => setTimeout(r, 100))
  while ((stillLoading() || stillDrawing()) && Date.now() < end)
  waiting = false
  // Not when they have gone to another page meanwhile.
  if (listeners.size > 0 && window.location.pathname === page) window.print()
  setWanted(false)
}

function onKey(e: KeyboardEvent) {
  // No key at all: Chrome says so when it fills in a form.
  if (e.key?.toLowerCase() !== 'p' || !(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey) return
  if (!waiting && !stillLoading()) return
  e.preventDefault()
  if (!waiting) void printWhenReady()
}
const onBeforePrint = () => setWanted(true)
const onAfterPrint = () => setWanted(false)

function subscribe(listener: () => void): () => void {
  if (listeners.size === 0) {
    window.addEventListener('keydown', onKey)
    window.addEventListener('beforeprint', onBeforePrint)
    window.addEventListener('afterprint', onAfterPrint)
  }
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
    if (listeners.size > 0) return
    window.removeEventListener('keydown', onKey)
    window.removeEventListener('beforeprint', onBeforePrint)
    window.removeEventListener('afterprint', onAfterPrint)
    wanted = false
  }
}

/** True while the page is about to be printed: load what is on it, near the screen or not. */
export function usePrinting(): boolean {
  return useSyncExternalStore(subscribe, () => wanted, () => false)
}

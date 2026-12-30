import { useCallback, useEffect, useRef, type MouseEvent, type PointerEvent } from 'react'

const LONG_MS = 500
const STILL_PX = 10

export interface TileHandlers {
  onPointerDown: (e: PointerEvent) => void
  onPointerMove: (e: PointerEvent) => void
  onPointerUp: () => void
  onPointerCancel: () => void
  onContextMenu: (e: MouseEvent) => void
  onClickCapture: (e: MouseEvent) => void
}

/**
 * A long press or a right click on a photo selects it (Andrew, 2026-12-29). *select* must do
 * no harm twice: Android sends its context menu event for a long press as well. The answer is
 * the same function as long as *select* is.
 */
export function usePhotoPress(select: (id: string) => void): (id: string) => TileHandlers {
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const from = useRef({ x: 0, y: 0 })
  // The finger is still to be lifted, and the browser may make a click of that.
  const swallow = useRef(false)
  useEffect(() => () => clearTimeout(timer.current), [])

  return useCallback((id) => {
    const stop = () => clearTimeout(timer.current)
    return {
      onPointerDown(e) {
        stop()
        swallow.current = false
        if (e.pointerType === 'mouse') return // the mouse has its right button
        from.current = { x: e.clientX, y: e.clientY }
        timer.current = setTimeout(() => {
          swallow.current = true
          select(id)
        }, LONG_MS)
      },
      onPointerMove(e) {
        if (Math.hypot(e.clientX - from.current.x, e.clientY - from.current.y) > STILL_PX) stop()
      },
      onPointerUp: stop,
      onPointerCancel: stop, // the browser took it for a scroll
      onContextMenu(e) {
        e.preventDefault()
        stop()
        select(id)
      },
      onClickCapture(e) {
        // A click by keyboard has no count (detail 0): never the end of a long press.
        if (swallow.current && e.detail !== 0) e.stopPropagation()
        swallow.current = false
      },
    }
  }, [select])
}

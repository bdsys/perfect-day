import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react'
import type { PhotoMonth } from '../lib/photoDays'

interface Props {
  months: PhotoMonth[]
  /** Its children are the months, in this order, each with `data-month`. */
  list: RefObject<HTMLElement | null>
}

/** Straight to a month of the library, and which one is on screen (Andrew, 2026-12-30). */
export function GoToMonth({ months, list }: Props) {
  const [at, setAt] = useState(months[0].key)
  const picked = useRef<string | null>(null)
  const parts = () => Array.from(list.current?.children ?? []) as HTMLElement[]

  useEffect(() => {
    function look() {
      const all = Array.from(list.current?.children ?? []) as HTMLElement[]
      if (all.length === 0) return
      // Where a month stops when it is gone to: right below the bar.
      const line = (parseFloat(getComputedStyle(all[0]).scrollMarginTop) || 0) + 1
      const top = all.filter((el) => el.getBoundingClientRect().top <= line).at(-1) ?? all[0]
      const atTheEnd = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2
      // The last months can't get up there: then it is the one that was picked.
      if (!atTheEnd) picked.current = null
      const chosen = all.find((el) => el.dataset.month === picked.current)
      setAt((chosen ?? top).dataset.month!)
    }
    // Photos came or went: months moved without a scroll.
    const frame = requestAnimationFrame(look)
    window.addEventListener('scroll', look, { passive: true })
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('scroll', look)
    }
  }, [list, months])

  function go(key: string) {
    picked.current = key
    setAt(key)
    parts().find((el) => el.dataset.month === key)?.scrollIntoView({ block: 'start' })
  }

  // The keyboard goes on from there too, not from the newest photo.
  function onKeyDown(e: KeyboardEvent) {
    if (e.key !== 'Tab' || e.shiftKey) return
    const next = parts().find((el) => el.dataset.month === at)?.querySelector<HTMLElement>('button:enabled')
    if (!next) return
    e.preventDefault()
    next.focus()
  }

  const years = [...new Set(months.map((m) => m.year))]
  const option = (m: PhotoMonth) => <option key={m.key} value={m.key}>{`${m.name} (${m.count})`}</option>
  return (
    <label className="photo-go-to">
      <span>Go to</span>
      <select className="month-jump" value={months.some((m) => m.key === at) ? at : months[0].key} onChange={(e) => go(e.target.value)} onKeyDown={onKeyDown}>
        {years.map((year) => {
          const of = months.filter((m) => m.year === year)
          return year === null ? of.map(option) : <optgroup key={year} label={year}>{of.map(option)}</optgroup>
        })}
      </select>
    </label>
  )
}

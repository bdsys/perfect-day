'use client'

import { useEffect, useRef, useState } from 'react'
import { getGif, searchGifs, type Gif } from '@/lib/klipy'

interface Props {
  gifKey: string
  /** One was tapped and is on its way (true), or it isn't any more. Must not change between renders. */
  onPicking: (picking: boolean) => void
  onPick: (gif: Gif) => void
  onClose: () => void
}

/** Search KLIPY and pick one (row 149). Nothing is asked of KLIPY before a search. */
export function GifPicker({ gifKey, onPicking, onPick, onClose }: Props) {
  const [words, setWords] = useState('')
  const [found, setFound] = useState<Gif[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  // Counts what was asked: an older answer, or one after closing, is dropped.
  const asked = useRef(0)
  useEffect(() => () => {
    asked.current = -1
    onPicking(false)
  }, [onPicking])
  const box = useRef<HTMLDivElement>(null)
  // The results open below the edge of a small screen.
  useEffect(() => {
    if (found?.length) box.current?.scrollIntoView?.({ block: 'nearest' })
  }, [found])

  async function ask<T>(work: Promise<T>, then: (answer: T) => void, failed: string, picking = false) {
    const mine = ++asked.current
    onPicking(picking)
    setBusy(true)
    setProblem(null)
    try {
      const answer = await work
      if (asked.current === mine) then(answer)
    } catch {
      if (asked.current === mine) setProblem(failed)
    } finally {
      if (asked.current === mine) {
        setBusy(false)
        onPicking(false)
      }
    }
  }

  const missing = 'That GIF could not be added. Pick another.'

  return (
    <div
      ref={box}
      className="gif-picker"
      role="group"
      aria-label="Add a GIF"
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose()
      }}
    >
      <form
        role="search"
        onSubmit={(e) => {
          e.preventDefault()
          if (!words.trim()) return
          setFound(null)
          void ask(searchGifs(gifKey, words.trim()), setFound, 'GIFs could not be searched. Try again.')
        }}
      >
        <input
          type="text"
          aria-label="Search KLIPY"
          placeholder="Search KLIPY"
          enterKeyHint="search"
          autoFocus
          maxLength={100}
          value={words}
          onChange={(e) => setWords(e.target.value)}
        />
        <button type="submit" className="btn btn-secondary">Search</button>
      </form>
      <p className="talk-note">Powered by KLIPY. It sees your internet address and what you search for.</p>
      <div role="status">
        {busy && <p className="talk-note">Loading…</p>}
        {found?.length === 0 && <p>No GIFs found. Try other words.</p>}
      </div>
      {problem && <p className="error-message" role="alert">{problem}</p>}
      {found && found.length > 0 && (
        <div className="gif-grid">
          {found.map((gif) => (
            <button
              key={gif.slug}
              type="button"
              // The one from a search has a name we don't keep: get its plain one.
              onClick={() => void ask(getGif(gifKey, gif.slug), (g) => (g ? onPick(g) : setProblem(missing)), missing, true)}
            >
              <picture>
                <source media="(prefers-reduced-motion: reduce)" srcSet={gif.still} />
                { }
                <img src={gif.url} alt={gif.title} width={gif.width} height={gif.height} loading="lazy" referrerPolicy="no-referrer" />
              </picture>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

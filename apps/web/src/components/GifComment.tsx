'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { getGif, type Gif } from '@/lib/klipy'
import { useNearScreen } from '@/lib/useNearScreen'

interface Props {
  gifKey: string | null
  slug: string
  start?: Gif
  /** Loads when it comes near the screen (row 158). Otherwise nothing is asked of KLIPY until it is tapped. */
  byItself: boolean
  hidden: boolean
  onHide: (hidden: boolean) => void
}

/** The GIF in a comment (row 149). */
export function GifComment({ gifKey, ...rest }: Props) {
  return (
    <div className="gif-comment">
      {gifKey ? <Shown gifKey={gifKey} {...rest} /> : <Unavailable />}
    </div>
  )
}

const Unavailable = () => <p className="talk-note" role="status">This GIF can’t be shown right now.</p>

function Shown({ gifKey, slug, start, byItself, hidden, onHide }: Props & { gifKey: string }) {
  const [gif, setGif] = useState<Gif | null>(start ?? null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  // Once: one that failed waits for a tap.
  const asked = useRef(!!start)
  const [box, near] = useNearScreen<HTMLDivElement>(byItself && !hidden && !start)

  const show = useCallback(async () => {
    asked.current = true
    setBusy(true)
    setFailed(false)
    const got = await getGif(gifKey, slug).catch(() => null)
    setGif(got)
    setFailed(!got)
    setBusy(false)
  }, [gifKey, slug])

  useEffect(() => {
    if (byItself && near && !hidden && !asked.current) void show()
  }, [byItself, near, hidden, show])

  const visible = gif && !hidden
  function tapped() {
    onHide(!!visible)
    if (!gif) void show()
  }

  return (
    <div ref={box}>
      {visible && (
        // eslint-disable-next-line @next/next/no-img-element -- KLIPY's rules: straight from it, never through us
        <img
          src={gif.url}
          alt={gif.title}
          width={gif.width}
          height={gif.height}
          referrerPolicy="no-referrer"
          onError={() => {
            setGif(null)
            setFailed(true)
          }}
        />
      )}
      {failed && <Unavailable />}
      <button type="button" className="talk-action" disabled={busy} onClick={tapped}>
        {visible ? 'Hide GIF' : busy ? 'Loading…' : 'Show GIF'}
      </button>
    </div>
  )
}

'use client'

import { useState } from 'react'
import { getGif, type Gif } from '@/lib/klipy'

/** The GIF in a comment (row 149): nothing is asked of KLIPY until it is tapped. */
export function GifComment({ gifKey, slug, start }: { gifKey: string | null; slug: string; start?: Gif }) {
  const [gif, setGif] = useState<Gif | null>(start ?? null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)

  async function show(key: string) {
    setBusy(true)
    setFailed(false)
    const got = await getGif(key, slug).catch(() => null)
    setGif(got)
    setFailed(!got)
    setBusy(false)
  }

  return (
    <div className="gif-comment">
      {gif && (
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
      {(failed || !gifKey) && <p className="talk-note" role="status">This GIF can’t be shown right now.</p>}
      {gifKey && (
        <button type="button" className="talk-action" disabled={busy} onClick={() => (gif ? setGif(null) : void show(gifKey))}>
          {gif ? 'Hide GIF' : busy ? 'Loading…' : 'Show GIF'}
        </button>
      )}
    </div>
  )
}

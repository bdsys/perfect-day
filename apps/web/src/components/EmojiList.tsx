'use client'

import { useCallback, useState } from 'react'
import { defaultEmojiDataResolver, EmojiPicker, type EmojiDataResolver } from 'frimousse'

interface Props {
  onPick: (emoji: string) => void
  onClose: () => void
}

/** Search the emoji and pick one (row 168). The list is our own copy, in public/emoji: left to
 *  itself the package asks another company for it. */
export default function EmojiList({ onPick, onClose }: Props) {
  const [failed, setFailed] = useState(false)
  // The package keeps saying "Loading" when the list doesn't come.
  const load = useCallback<EmojiDataResolver>(async (locale, options) => {
    try {
      return await defaultEmojiDataResolver(locale, options)
    } catch (e) {
      if (!options.signal?.aborted) setFailed(true)
      throw e
    }
  }, [])

  return (
    <div
      className="emoji-list"
      role="group"
      aria-label="Add an emoji"
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose()
      }}
    >
      {failed ? (
        <p className="error-message" role="alert">Emoji could not be loaded. Try again.</p>
      ) : (
        <EmojiPicker.Root emojibaseUrl="/emoji" resolveEmojiData={load} onEmojiSelect={({ emoji }) => onPick(emoji)}>
          <div className="emoji-search">
            <EmojiPicker.Search aria-label="Search emoji" placeholder="Search emoji" autoFocus />
            <EmojiPicker.SkinToneSelector className="btn btn-secondary" />
          </div>
          <EmojiPicker.Viewport className="emoji-view">
            <EmojiPicker.Loading>Loading…</EmojiPicker.Loading>
            <EmojiPicker.Empty>No emoji found.</EmojiPicker.Empty>
            <EmojiPicker.List />
          </EmojiPicker.Viewport>
        </EmojiPicker.Root>
      )}
    </div>
  )
}

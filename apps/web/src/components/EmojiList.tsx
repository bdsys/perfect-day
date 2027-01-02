'use client'

import { defaultEmojiDataResolver, EmojiPicker, type EmojiDataResolver } from 'frimousse'

export interface EmojiListProps {
  onPick: (emoji: string) => void
  /** The emoji didn't come. The package itself would say "Loading…" for ever. */
  onFail: () => void
}

/** Search the emoji and pick one (row 168). They are our own copy, in public/emoji: left to itself
 *  the package asks another company for them. */
export default function EmojiList({ onPick, onFail }: EmojiListProps) {
  const load: EmojiDataResolver = async (locale, options) => {
    try {
      return await defaultEmojiDataResolver(locale, options)
    } catch (e) {
      if (!options.signal?.aborted) onFail() // aborted: closed before they came
      throw e
    }
  }

  return (
    <EmojiPicker.Root emojibaseUrl="/emoji" resolveEmojiData={load} onEmojiSelect={({ emoji }) => onPick(emoji)}>
      <div className="emoji-search">
        {/* "text", as our other search boxes, for their looks. */}
        <EmojiPicker.Search type="text" aria-label="Search emoji" placeholder="Search emoji" autoFocus />
        <EmojiPicker.SkinToneSelector className="btn btn-secondary" />
      </div>
      <EmojiPicker.Viewport className="emoji-view">
        <EmojiPicker.Loading>Loading…</EmojiPicker.Loading>
        <EmojiPicker.Empty>No emoji found.</EmojiPicker.Empty>
        <EmojiPicker.List />
      </EmojiPicker.Viewport>
    </EmojiPicker.Root>
  )
}

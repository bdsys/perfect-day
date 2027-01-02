import { createContext, useContext, useEffect, useEffectEvent, useState, type InputHTMLAttributes, type ReactNode } from 'react'

type Load = (locale: string, options: object) => Promise<unknown>
interface RootProps {
  children: ReactNode
  emojibaseUrl?: string
  onEmojiSelect: (e: { emoji: string; label: string }) => void
  resolveEmojiData: Load
}

/** Stands in for the emoji list: one emoji, once the list has loaded. */
export function fakeFrimousse(load: Load) {
  const Picked = createContext<{ ready: boolean; pick: () => void }>({ ready: false, pick: () => {} })
  const Pass = ({ children }: { children?: ReactNode }) => <>{children}</>
  function Root({ children, emojibaseUrl, onEmojiSelect, resolveEmojiData }: RootProps) {
    const [ready, setReady] = useState(false)
    const load = useEffectEvent(resolveEmojiData)
    useEffect(() => {
      const stop = new AbortController()
      load('en', { emojibaseUrl, signal: stop.signal }).then(() => setReady(true), () => {})
      return () => stop.abort()
    }, [emojibaseUrl])
    return <Picked.Provider value={{ ready, pick: () => onEmojiSelect({ emoji: '🎉', label: 'Party popper' }) }}>{children}</Picked.Provider>
  }
  function List() {
    const { ready, pick } = useContext(Picked)
    return ready ? <button type="button" onClick={pick}>🎉</button> : null
  }
  return {
    EmojiPicker: {
      Root, List, Viewport: Pass, Loading: Pass, Empty: () => null, SkinToneSelector: () => null,
      Search: (props: InputHTMLAttributes<HTMLInputElement>) => <input type="search" {...props} />,
    },
    defaultEmojiDataResolver: load,
  }
}

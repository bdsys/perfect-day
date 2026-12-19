'use client'

import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import Avatar from '@/components/Avatar'
import { api, type Person } from '@/lib/api'

type LoadPicture = (personId: string) => Promise<string | null>

const Pictures = createContext<LoadPicture>(async () => null)

/**
 * Wrap a page in this to show other people's pictures on it: each person's is fetched
 * once, however many cards they are on, and forgotten when the page goes away, so someone
 * removed from a diary doesn't keep it.
 */
export function PeoplePictures({ children }: { children: React.ReactNode }) {
  const cache = useRef(new Map<string, Promise<string | null>>())

  const load = useCallback<LoadPicture>((personId) => {
    const known = cache.current.get(personId)
    if (known) return known
    const picture = api.people.avatar(personId).then(
      (blob) => URL.createObjectURL(blob),
      () => null,
    )
    cache.current.set(personId, picture)
    return picture
  }, [])

  useEffect(() => {
    const pictures = cache.current
    return () => {
      for (const picture of pictures.values()) {
        void picture.then((url) => {
          if (url) URL.revokeObjectURL(url)
        })
      }
      pictures.clear()
    }
  }, [])

  return <Pictures.Provider value={load}>{children}</Pictures.Provider>
}

/** Another person's picture, icon or first letter. Their picture needs PeoplePictures above. */
export function PersonAvatar({ person, size }: { person: Person; size: number }) {
  const load = useContext(Pictures)
  const hasPicture = person.avatar.kind === 'photo'
  const [loaded, setLoaded] = useState<{ personId: string; url: string | null } | null>(null)

  useEffect(() => {
    if (!hasPicture) return
    let cancelled = false
    void load(person.id).then((url) => {
      if (!cancelled) setLoaded({ personId: person.id, url })
    })
    return () => {
      cancelled = true
    }
  }, [hasPicture, person.id, load])

  const url = loaded?.personId === person.id ? loaded.url : null
  // Avatar takes the first letter of what it is given; here that is the name.
  return <Avatar avatar={person.avatar} email={person.name} photoUrl={url} size={size} />
}

import { api, ApiError } from './api'

/** How long one photo may take. Sending it again is safe, so a request that hangs is given up. */
const LIMIT_MS = 20_000

export function inTime<T>(work: Promise<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new DOMException('It took too long.', 'TimeoutError')), LIMIT_MS)
    work.then(resolve, reject).finally(() => clearTimeout(timer))
  })
}

export interface Attached {
  added: string[]
  /** No longer in the library. */
  missing: string[]
  /** What stopped it; the photos after it were not tried. */
  failure: unknown
}

/** Library photos onto an entry, one after another, until one is refused. */
export async function attachPhotos(entryId: string, ids: string[]): Promise<Attached> {
  const added: string[] = []
  const missing: string[] = []
  for (const id of ids) {
    try {
      await inTime(api.photos.attachToEntry(entryId, id))
      added.push(id)
    } catch (e) {
      if (!(e instanceof ApiError && e.code === 'photo_not_found')) return { added, missing, failure: e }
      missing.push(id)
    }
  }
  return { added, missing, failure: null }
}

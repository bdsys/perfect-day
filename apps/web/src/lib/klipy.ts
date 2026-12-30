/**
 * GIFs from KLIPY (row 149). The only file that knows it.
 *
 * KLIPY's rules want each person's own browser to ask, so whoever searches or shows a GIF
 * connects to it: call these only after a tap, or for a GIF on screen when the person's switch
 * for that is on (`useShowGifs`). No referrer, no cookies and none of its numbers
 * for a person (`customer_id`). Never keep a GIF's address or file, only its short name.
 * https://docs.klipy.com/integration-requirements
 */
export interface Gif {
  /** From a search it has an ending that stands for what was searched for; getGif's has none. */
  slug: string
  title: string
  url: string
  /** The same picture, not moving. */
  still: string
  width: number
  height: number
}

interface Picture { url: string; width: number; height: number }
interface Item {
  type?: string
  slug?: string
  title?: string
  file?: { sm?: { webp?: Picture; jpg?: Picture } }
}

async function ask(key: string, what: string, params: Record<string, string>): Promise<Gif[]> {
  try {
    const r = await fetch(
      `https://api.klipy.com/api/v1/${encodeURIComponent(key)}/gifs/${what}?${new URLSearchParams(params)}`,
      { referrerPolicy: 'no-referrer', credentials: 'omit' },
    )
    if (!r.ok) throw new Error()
    const items: Item[] = (await r.json()).data.data
    return items.flatMap(({ type, slug, title, file }) => {
      const picture = file?.sm?.webp
      if (type !== 'gif' || !slug || !picture) return []
      return [{ slug, title: title || 'GIF', still: file?.sm?.jpg?.url ?? picture.url, ...pick(picture) }]
    })
  } catch {
    // Said again without the cause: the browser's own words can hold the address, and the key.
    throw new Error('KLIPY did not answer')
  }
}

const pick = ({ url, width, height }: Picture) => ({ url, width, height })

/** In KLIPY's order, which its rules say to keep; its strictest filter. */
export const searchGifs = (key: string, words: string) =>
  ask(key, 'search', { q: words, per_page: '24', content_filter: 'high', format_filter: 'webp,jpg' })

/** One by its short name, or null when KLIPY no longer has it. */
export const getGif = async (key: string, slug: string): Promise<Gif | null> =>
  (await ask(key, 'items', { slugs: slug }))[0] ?? null

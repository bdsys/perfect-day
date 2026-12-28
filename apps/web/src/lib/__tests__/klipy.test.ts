import { getGif, searchGifs } from '../klipy'

const answer = (data: unknown[], ok = true) => ({ ok, json: async () => ({ result: true, data: { data } }) })
const item = (slug: string, over = {}) => ({
  id: 1, slug, title: 'Happy dance', type: 'gif',
  file: { sm: { webp: { url: `https://static.klipy.com/${slug}.webp`, width: 220, height: 235 }, jpg: { url: `https://static.klipy.com/${slug}.jpg`, width: 220, height: 235 } } },
  ...over,
})
const ask = jest.fn()
beforeEach(() => { ask.mockReset(); global.fetch = ask as never })

it('a search sends the words, the filter and the key, and nothing about the person', async () => {
  ask.mockResolvedValue(answer([item('a--k6Q7H0SRE')]))
  expect(await searchGifs('KEY', 'high five & cake')).toEqual([
    { slug: 'a--k6Q7H0SRE', title: 'Happy dance', url: 'https://static.klipy.com/a--k6Q7H0SRE.webp', still: 'https://static.klipy.com/a--k6Q7H0SRE.jpg', width: 220, height: 235 },
  ])
  const [address, options] = ask.mock.calls[0]
  const url = new URL(address)
  expect(url.origin + url.pathname).toBe('https://api.klipy.com/api/v1/KEY/gifs/search')
  expect(Object.fromEntries(url.searchParams)).toEqual({ q: 'high five & cake', per_page: '24', content_filter: 'high', format_filter: 'webp,jpg' })
  expect(options).toMatchObject({ referrerPolicy: 'no-referrer', credentials: 'omit' })
})

it('leaves out what is not a GIF, or has no picture', async () => {
  ask.mockResolvedValue(answer([{ type: 'ad', content: '<b>Buy</b>' }, item('b', { file: {} }), item('c')]))
  expect((await searchGifs('KEY', 'x')).map((g) => g.slug)).toEqual(['c'])
})

it('gets one by its short name, with the plain name KLIPY gives back', async () => {
  ask.mockResolvedValue(answer([item('a')]))
  expect((await getGif('KEY', 'a--k6Q7H0SRE'))?.slug).toBe('a')
  expect(ask.mock.calls[0][0]).toBe('https://api.klipy.com/api/v1/KEY/gifs/items?slugs=a--k6Q7H0SRE')
})

it('null for one that is gone; a refusal is an error that doesn’t name the key', async () => {
  ask.mockResolvedValue(answer([]))
  expect(await getGif('KEY', 'gone')).toBeNull()
  ask.mockResolvedValue(answer([], false))
  await expect(getGif('KEY', 'a')).rejects.toThrow(/^KLIPY did not answer$/)
  ask.mockRejectedValue(new TypeError('failed https://api.klipy.com/api/v1/KEY/'))
  await expect(getGif('KEY', 'a')).rejects.toThrow(/^KLIPY did not answer$/)
})

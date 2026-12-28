import { foundParts } from '../foundWords'

/** The text with the marked parts in brackets. */
const shown = (text: string, typed: string) =>
  foundParts(text, typed).map((p) => (p.found ? `[${p.text}]` : p.text)).join('')

it.each([
  // Same rules as the server's search (services/find_entries.py).
  ['every word, wherever it is, whatever its case', 'Zoo day: the zookeeper waved', 'ZOO day', '[Zoo] [day]: the [zoo]keeper waved'],
  ['accents don’t matter, either way', 'Café, a cafe and Zoë', 'cafe zoe', '[Café], a [cafe] and [Zoë]'],
  ['an accent stored as its own character stays with its letter', 'Cafe\u0301 au lait', 'café', '[Cafe\u0301] au lait'],
  ['curly quotes match straight ones', 'Grandma’s garden', "grandma's", '[Grandma’s] garden'],
  ['one character that stands for several', 'The ﬁrst step', 'fir', 'The [ﬁr]st step'],
  ['overlapping words are one mark', 'sunflower', 'sunf flow', '[sunflow]er'],
  ['touching ones too', 'sunflower', 'sun flower', '[sunflower]'],
  ['a pattern is ordinary text', 'a (b) .* 100%', '.* 100%', 'a (b) [.*] [100%]'],
  ['emoji are not cut in half', '🎂🎈 party', '🎈', '🎂[🎈] party'],
  ['a one-letter word only on its own, not in every word', 'I had a banana', 'a banana', 'I had [a] [banana]'],
  ['nothing found', 'Swings', 'slide', 'Swings'],
  ['nothing typed', 'Swings', '  ', 'Swings'],
  ['no text', '', 'slide', ''],
])('%s', (_name, text, typed, expected) => {
  expect(shown(text, typed)).toBe(expected)
})

it('more than ten different words are looked for as one phrase, as the server does', () => {
  const eleven = 'one two three four five six seven eight nine ten eleven'
  expect(shown(`${eleven}. One more`, eleven)).toBe(`[${eleven}]. One more`)
})

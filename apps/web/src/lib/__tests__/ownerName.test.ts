import { ownerLabel } from '@/lib/ownerName'

it.each([
  ['Sam', 'Sam'],
  ['Someone', 'the owner'], // what the server sends for an owner without a name
  [undefined, 'the owner'],
  ['', 'the owner'],
])('%s reads as "%s" inside a sentence', (name, words) => {
  expect(ownerLabel(name)).toBe(words)
})

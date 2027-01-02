import { insertName, matching, mentionAt, namesIn } from '../mention'

/** "|" is the cursor. */
function at(marked: string) {
  const [before, after] = marked.split('|')
  return mentionAt(before + after, before.length)
}

it.each([
  ['We went with @ka|', 13, 'ka'],
  ['@K|', 0, 'K'],
  ['First line\n@ka|', 11, 'ka'],
  ['(@ka|)', 1, 'ka'],
  ['With @kate l| today', 5, 'kate l'],
  ['@sam and @ka|', 9, 'ka'],
  ['With @é|', 5, 'é'],
])('finds the name being typed in %j', (text, start, query) => {
  expect(at(text)).toEqual({ start, query })
})

it.each([
  'We went with @|', // nothing typed yet
  'sam@ka|', // an email address
  'No sign here|',
  '@ka\nnext line|',
  '@ ka|',
  '@7|',
  '|@ka',
])('finds none in %j', (text) => {
  expect(at(text)).toBeNull()
})

it('writes the name in place of what was typed, and says where to go on', () => {
  expect(insertName('A castle with @ka today', 14, 17, 'Kate')).toEqual({ text: 'A castle with Kate today', caret: 18 })
  expect(insertName('With @ka', 5, 8, 'Kate')).toEqual({ text: 'With Kate', caret: 9 })
})

it('matches the start of any part of a name, whatever the capitals and accents', () => {
  const people = ['Kate Lass', 'Grandma Kay', 'René', 'Sam'].map((name) => ({ name }))
  const names = (query: string) => matching(people, query).map((p) => p.name)
  expect(names('ka')).toEqual(['Kate Lass', 'Grandma Kay'])
  expect(names('KATE L')).toEqual(['Kate Lass'])
  expect(names('rene')).toEqual(['René'])
  expect(names('ate')).toEqual([])
  expect(names('kate went')).toEqual([])
})

it.each(['❤️Kate', 'Kate❤️', '1️⃣Kate', '🎉Kate🎉'])('an emoji beside a name leaves it a name: %s', (text) => {
  expect(namesIn(text, ['Kate'])).toHaveLength(1)
})

it('a letter with an accent of its own still makes another word', () => {
  expect(namesIn('Kate\u0301', ['Kate'])).toHaveLength(0)
})

import { render } from '@testing-library/react'
import { NamedText } from '@/components/NamedText'

const marked = (text: string, names: string[]) => {
  const { container } = render(<p><NamedText text={text} names={names} /></p>)
  expect(container.textContent).toBe(text) // never changes the words
  return [...container.querySelectorAll('.tagged-name')].map((e) => e.textContent)
}

it.each<[string, string, string[], string[]]>([
  ['each time it is there', 'Kate dug. Then Kate swam.', ['Kate'], ['Kate', 'Kate']],
  ['beside punctuation', '(Kate), Kate’s hat', ['Kate'], ['Kate', 'Kate']],
  ['not inside another word', 'Katelyn and MaryKate', ['Kate'], []],
  ['not beside a letter with an accent', 'Zoé Zoéë', ['Zoé'], ['Zoé']],
  ['the longest name first', 'Kate Jones and Kate', ['Kate', 'Kate Jones'], ['Kate Jones', 'Kate']],
  ['signs in a name are only signs', 'J. (Jo) came', ['J. (Jo)', '.*'], ['J. (Jo)']],
  ['exactly as written', 'kate', ['Kate'], []],
  ['nobody tagged', 'Kate', [], []],
  ['an empty name', 'Kate', [''], []],
])('%s', (_, text, names, found) => {
  expect(marked(text, names)).toEqual(found)
})

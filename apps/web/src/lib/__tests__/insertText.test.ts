import { insertText } from '@/lib/insertText'

it.each([
  ['in the middle', 'Good day', 4, 4, { text: 'Good🎉 day', caret: 6 }],
  ['over what is selected', 'Good day', 5, 8, { text: 'Good 🎉', caret: 7 }],
  ['in an empty box', '', 0, 0, { text: '🎉', caret: 2 }],
  ['at the end, when the place is past it', 'Hi', 9, 9, { text: 'Hi🎉', caret: 4 }],
])('puts it %s', (_, text, start, end, expected) => {
  expect(insertText(text, start, end, '🎉')).toEqual(expected)
})

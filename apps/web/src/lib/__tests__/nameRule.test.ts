import { nameRuleWord } from '../nameRule'

// The same table as apps/api/tests/unit/test_name_rule.py.
const NAMES: [string, string, string | null][] = [
  ['Emma Rose', 'child', 'Emma'],
  [' emma ', 'self', 'emma'],
  ['Emma,', 'child', 'Emma'],
  ['The  Lasses', 'family', 'The Lasses'],
  [' The\tLasses! ', 'family', 'The Lasses'],
  ['J', 'child', null],
  ['J Smith', 'child', null],
  ['J Smith', 'family', 'J Smith'],
  ['', 'child', null],
  ['   ', 'family', null],
  ['123 Emma', 'child', null],
  ["O'Neil", 'other_person', "O'Neil"],
  ['Anne-Marie Kim', 'child', 'Anne-Marie'],
  ['A.J.', 'child', 'A.J'],
  ['(Mia) Kim', 'child', 'Mia'],
  ['«Mia,', 'child', 'Mia'],
  ['Emma2', 'child', 'Emma'],
  ['Zoë', 'child', 'Zoë'],
  ['Zoë Kim', 'child', 'Zoë'],
  ['Zoë Kim', 'child', 'Zoë'], // e plus a combining mark becomes one letter
  ['李明', 'child', '李明'],
  ['李', 'child', null],
  [' Emma Rose', 'child', 'Emma'],
]

it.each(NAMES)('%j with relation %s gives %j', (name, relation, word) => {
  expect(nameRuleWord(name, relation)).toBe(word)
})

it('counts no relation as self', () => {
  expect(nameRuleWord('Emma Rose', null)).toBe('Emma')
})

// A mark at the end stays (row 77). Mirrors MARK_NAMES in apps/api/tests/unit/test_name_rule.py.
const MARK_NAMES: [string, string, string | null][] = [
  ['मीरा', 'child', 'मीरा'],
  ['मी', 'child', 'मी'],
  ['मीरा!', 'child', 'मीरा'],
  ['Emma❤️', 'child', 'Emma'], // an emoji's variation selector is not a letter's mark
  ['Emma1️⃣', 'child', 'Emma'],
]

it.each(MARK_NAMES)('%j with relation %s keeps its mark: %j', (name, relation, word) => {
  expect(nameRuleWord(name, relation)).toBe(word)
})

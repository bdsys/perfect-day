/**
 * The word the name rule looks for, or null when the name gives nothing usable.
 * Mirrors `name_rule_word` in apps/api/app/services/name_rule.py: the whole name
 * (spaces tidied) for a family, else the first word; it starts with a letter and
 * ends with a letter or a combining mark (row 77); under 2 characters (counted by code point) means no rule.
 * A null relation counts as `self`, as the form sends.
 */
export function nameRuleWord(name: string, relation: string | null): string | null {
  const parts = name.normalize('NFC').split(/\s+/).filter(Boolean)
  const text = relation === 'family' ? parts.join(' ') : (parts[0] ?? '')
  const word = text.replace(/^[^\p{L}]+/u, '').replace(/[^\p{L}\p{M}]+$/u, '')
  return [...word].length >= 2 ? word : null
}

import { stillThere } from '@/lib/entryAudience'

const list = (...ids: string[]) => ids.map((id) => ({ id }))

describe('stillThere', () => {
  it('drops an entry the first page no longer has', () => {
    expect(stillThere(list('c', 'b', 'a'), list('c', 'a'), false)).toEqual(list('c', 'a'))
  })

  it('keeps older entries, which the first page does not reach', () => {
    expect(stillThere(list('d', 'c', 'b', 'a'), list('d', 'b'), true)).toEqual(list('d', 'b', 'a'))
  })

  it('keeps older entries when the first page ends with one that is new here', () => {
    expect(stillThere(list('d', 'c', 'b', 'a'), list('d', 'b', 'new'), true)).toEqual(list('d', 'b', 'a'))
  })

  it('adds nothing, and gives the same list back when nothing is gone', () => {
    const shown = list('b', 'a')
    expect(stillThere(shown, list('c', 'b', 'a'), false)).toBe(shown)
  })

  it('drops everything when nothing is left, or a page of only newer entries came', () => {
    expect(stillThere(list('b', 'a'), [], false)).toEqual([])
    expect(stillThere(list('b', 'a'), list('d', 'c'), false)).toEqual([])
  })
})

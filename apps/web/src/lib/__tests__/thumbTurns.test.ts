import { MAX_PARALLEL_THUMBS, takeTurn } from '../thumbTurns'

let started: string[]
let finish: Record<string, () => void>
const load = (id: string) => () => {
  started.push(id)
  return new Promise<void>((r) => { finish[id] = r })
}
const flush = async () => { for (let i = 0; i < 5; i++) await Promise.resolve() }
const ids = Array.from({ length: MAX_PARALLEL_THUMBS + 3 }, (_, i) => `p${i}`)

beforeEach(() => {
  started = []
  finish = {}
})
// What a test left running would hold its turns into the next one.
afterEach(async () => {
  for (let i = 0; i < 3; i++) {
    Object.values(finish).forEach((f) => f())
    await flush()
  }
})

it('starts a few, then the next in order as each one ends', async () => {
  ids.forEach((id) => takeTurn(load(id)))
  expect(started).toEqual(ids.slice(0, MAX_PARALLEL_THUMBS))
  finish.p2()
  await flush()
  expect(started).toEqual(ids.slice(0, MAX_PARALLEL_THUMBS + 1))
})

it('one given up while waiting never starts, and holds nobody up', async () => {
  const giveUp = ids.map((id) => takeTurn(load(id)))
  giveUp[MAX_PARALLEL_THUMBS]()
  finish.p0()
  await flush()
  expect(started).not.toContain(ids[MAX_PARALLEL_THUMBS])
  expect(started).toContain(ids[MAX_PARALLEL_THUMBS + 1])
})

it('giving up one that has started frees no extra turn', async () => {
  const giveUp = ids.map((id) => takeTurn(load(id)))
  giveUp[0]()
  await flush()
  expect(started).toHaveLength(MAX_PARALLEL_THUMBS)
})

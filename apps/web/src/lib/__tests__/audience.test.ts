import { audienceLine } from '@/lib/audience'

const line = (people: number, names: string[] = [], invited = 0) => audienceLine({ people, names, invited })

it.each([
  [line(0), 'Only you can see this.'],
  [line(0, [], 1), 'Only you can see this until the person you invited joins.'],
  [line(0, [], 2), 'Only you can see this until the people you invited join.'],
  [line(1, ['Ana']), 'Ana will see this.'],
  [line(2, ['Ana', 'Ben']), 'Ana and Ben will see this.'],
  [line(3, ['Ana', 'Ben']), 'Ana, Ben and 1 other person will see this.'],
  [line(5, ['Ana', 'Ben', 'Cy', 'Di', 'Ed']), 'Ana, Ben, Cy and 2 other people will see this.'],
  [line(1, ['Ana'], 1), 'Ana will see this. 1 more is invited.'],
  [line(1), '1 other person will see this.'],
  [line(3), '3 other people will see this.'],
])('%s', (got, expected) => expect(got).toBe(expected))

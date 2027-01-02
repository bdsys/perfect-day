// Fetches the emoji list the picker shows (row 168): emojibase-data, MIT, into public/emoji/.
// It ships with the app so that nobody's browser asks another company for it. The files are
// committed, so builds never run this. For a newer one, change the version and the checksums
// (a wrong one is printed). Run: `npm run emoji`.
import { createHash } from 'node:crypto'
import { mkdirSync, writeFileSync } from 'node:fs'

const VERSION = '18.0.0'
const FILES = {
  'en/data.json': 'f8c561877ac08c3a33c96d1c02fd064b1dfbe24ddce8b6fd243ecb346ce96913',
  'en/messages.json': '6bffab078a0d90c4cca03bd3ff1045fdba33a77d31b1408b1cf1c414d7f1ab3c',
  LICENSE: null,
}
const to = new URL('../public/emoji/', import.meta.url)

const got = []
for (const [file, expected] of Object.entries(FILES)) {
  const res = await fetch(`https://cdn.jsdelivr.net/npm/emojibase-data@${VERSION}/${file}`)
  if (!res.ok) throw new Error(`${file}: ${res.status}`)
  const body = Buffer.from(await res.arrayBuffer())
  const sum = createHash('sha256').update(body).digest('hex')
  if (expected && sum !== expected) throw new Error(`${file} is not the expected file: ${sum}`)
  got.push([file, body])
}
mkdirSync(new URL('en/', to), { recursive: true })
for (const [file, body] of got) writeFileSync(new URL(file, to), body)

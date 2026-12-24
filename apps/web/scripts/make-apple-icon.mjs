// Makes the home-screen icons from src/app/icon.svg: src/app/apple-icon.png (iPhone) and
// the web app manifest's (src/app/manifest.ts) in public/.
// iOS shows transparent pixels as black, so the arcs go on white, with a margin
// so rounded corners never clip them; Android's round mask (the middle 80%) leaves them
// whole too. Run: `npm run icons`.
// sharp comes with Next (it resizes images); the PNGs are committed, so builds never run this.
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import sharp from 'sharp'

const app = new URL('../src/app/', import.meta.url)
const pub = new URL('../public/', import.meta.url)
const svg = readFileSync(new URL('icon.svg', app), 'utf8')

for (const [size, file] of [
  [180, new URL('apple-icon.png', app)],
  [192, new URL('icon-192.png', pub)],
  [512, new URL('icon-512.png', pub)],
]) {
  // Widen the 24-unit grid by 4 units on each side: the margin.
  const sized = svg.replace('viewBox="0 0 24 24"', `viewBox="-4 -4 32 32" width="${size}" height="${size}"`)
  await sharp(Buffer.from(sized))
    .flatten({ background: '#ffffff' })
    .removeAlpha()
    .png()
    .toFile(fileURLToPath(file))
}

import fs from 'fs'
import path from 'path'

const SRC = path.resolve(__dirname, '../..')
const css = fs.readFileSync(path.join(SRC, 'app/globals.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')

/** The variables of every block with exactly this selector. */
function block(selector: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [, sel, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (sel.trim() !== selector) continue
    for (const [, name, value] of body.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/g)) out[name] = value.trim()
  }
  return out
}

const light = block(':root')
const darkOnly = block(":root[data-theme='dark']")
const themes = { light, dark: { ...light, ...darkOnly } }

// Solid fills with white text: the same in both themes.
const SAME_IN_BOTH = ['--accent-fill', '--accent-fill-hover', '--danger-fill', '--on-fill']

function luminance(hex: string): number {
  const m = /^#([0-9a-f]{6})$/i.exec(hex)
  if (!m) throw new Error(`not a 6-digit colour: ${hex}`)
  const [r, g, b] = [0, 2, 4]
    .map((i) => parseInt(m[1].slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

// Text (or a word-like mark), then what it sits on.
const PAIRS: Array<[string, string]> = [
  ...['--bg', '--surface', '--neutral-bg', '--info-bg', '--suggest-bg', '--draft-bg', '--published-bg', '--error-bg'].flatMap(
    (b): Array<[string, string]> => [['--text', b], ['--text-muted', b]],
  ),
  ...['--bg', '--surface', '--draft-bg', '--suggest-bg', '--info-bg', '--published-bg', '--error-bg'].map((b): [string, string] => ['--accent', b]),
  ['--danger', '--bg'], ['--danger', '--surface'],
  ['--success-text', '--bg'], ['--success-text', '--surface'],
  ['--draft-text', '--draft-bg'],
  ['--published-text', '--published-bg'], ['--published-text', '--surface'],
  ['--error-text', '--error-bg'],
  ['--suggest-heading', '--suggest-bg'],
  ['--limit-green', '--bg'], ['--limit-green', '--surface'],
  ['--limit-red', '--bg'], ['--limit-red', '--surface'],
  ['--limit-yellow', '--bg'], ['--limit-yellow', '--limit-yellow-bg'],
  ['--text', '--limit-yellow-bg'],
  ['--on-fill', '--accent-fill'], ['--on-fill', '--accent-fill-hover'], ['--on-fill', '--danger-fill'],
]

describe.each(Object.entries(themes))('%s', (_, vars) => {
  it.each(PAIRS)('%s on %s can be read (4.5:1)', (fg, bg) => {
    expect(contrast(vars[fg], vars[bg])).toBeGreaterThanOrEqual(4.5)
  })
})

it('every colour has a dark value', () => {
  const missing = Object.keys(light).filter((n) => !(n in darkOnly) && !SAME_IN_BOTH.includes(n))
  expect(missing).toEqual([])
  expect(Object.keys(darkOnly).filter((n) => !(n in light))).toEqual([])
})

it('native controls follow the theme', () => {
  expect(css).toMatch(/:root\s*\{[^}]*color-scheme:\s*light;/)
  expect(css).toMatch(/:root\[data-theme='dark'\]\s*\{[^}]*color-scheme:\s*dark;/)
})

function sources(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name)
    if (e.isDirectory()) return e.name === '__tests__' ? [] : sources(p)
    return /\.tsx?$/.test(e.name) ? [p] : []
  })
}

// The photo viewer is dark in both themes; avatar tones are the same in both; the web app
// manifest is JSON for the phone, which knows no CSS variable.
const ALLOWED = ['components/PhotoLightbox.tsx', 'lib/avatarIcons.ts', 'app/manifest.ts']

it('no component types a colour itself', () => {
  const found = sources(SRC)
    .filter((f) => !ALLOWED.includes(path.relative(SRC, f)))
    .flatMap((f) =>
      fs.readFileSync(f, 'utf8').split('\n').flatMap((line, i) =>
        /['"\s(]#[0-9a-f]{3,8}\b|\brgba?\(|\bhsla?\(/i.test(line) ||
        (f.endsWith('.tsx') && /(color|background|fill|stroke)['"]?\s*[:=]\s*\{?['"](white|black|red|green|blue|gr[ae]y)\b/i.test(line))
          ? [`${path.relative(SRC, f)}:${i + 1}`]
          : [],
      ),
    )
  expect(found).toEqual([])
})

it('the style rules type no colour either, except shadows and the overlay button', () => {
  const rules = css.replace(/:root[^{]*\{[^}]*\}/g, '')
  expect(rules.match(/#[0-9a-f]{3,8}\b/gi) ?? []).toEqual([])
})

it('every variable used exists', () => {
  const used = new Set<string>()
  for (const text of [css, ...sources(SRC).map((f) => fs.readFileSync(f, 'utf8'))]) {
    for (const [, name] of text.matchAll(/var\((--[a-z0-9-]+)/g)) used.add(name)
  }
  expect([...used].filter((n) => !(n in light))).toEqual([])
})

it('hint text in empty fields uses a colour that can be read', () => {
  // Chrome draws unstyled fields on #3b3b3b in the dark set.
  expect(css).toMatch(/::placeholder\s*\{\s*color: var\(--text-muted\);\s*opacity: 1;\s*\}/)
  expect(contrast(themes.dark['--text-muted'], '#3b3b3b')).toBeGreaterThanOrEqual(4.5)
  expect(contrast(themes.light['--text-muted'], '#ffffff')).toBeGreaterThanOrEqual(4.5)
})

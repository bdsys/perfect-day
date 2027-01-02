import fs from 'fs'
import path from 'path'
import { render, screen } from '@testing-library/react'
import { renderToStaticMarkup } from 'react-dom/server'
import { HomePage } from '../HomePage'
import { PLANS_NOTE, PLAN_ROWS } from '@/lib/plans'

const href = (name: string, i = 0) => screen.getAllByRole('link', { name })[i].getAttribute('href')

it('says what Perfect Day is, in the approved words', () => {
  render(<HomePage />)
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
    'Your best days, automatically recorded and sharable to your closest family and friends',
  )
  for (const words of [
    'Perfect Day reads your Google Calendar and drafts a short diary entry about what you did. You add the photos, and the family you invite can read it.',
    'Example',
    'A morning at the zoo',
    'Your diary is never public. You invite each person who reads it.',
    'The AI never sees your photos.',
    'Photos are encrypted before they’re stored.',
  ]) {
    expect(screen.getByText(words)).toBeInTheDocument()
  }
  expect(screen.getByText(/Nothing is published until you do, unless you set a rule to share automatically\./)).toBeInTheDocument()
})

it('offers an account and signing in, and links to the privacy and AI pages', () => {
  render(<HomePage />)
  expect(href('Create an account')).toBe('/register')
  for (const i of [0, 1]) expect(href('Sign in', i)).toBe('/login')
  expect(href('What we do with AI')).toBe('/ai')
  expect(href('Privacy policy')).toBe('/privacy')
  expect(href('See the plans')).toBe('/plans')
})

it('can point its buttons at the app on another address', () => {
  render(<HomePage appUrl="https://app.example.com" />)
  expect(href('Create an account')).toBe('https://app.example.com/register')
  expect(href('Sign in')).toBe('https://app.example.com/login')
})

it('never promises that nobody else can read a diary: /ai says who can', () => {
  expect(renderToStaticMarkup(<HomePage />)).not.toMatch(/nobody else|no one else|only you/i)
})

it('gives the same numbers as the plans page', () => {
  const free = (label: string) => PLAN_ROWS.find((r) => r.label === label)!.values[0]
  expect(free('Diaries')).toBe('1')
  render(<HomePage />)
  expect(
    screen.getByText(`Free for one diary, with ${free('AI drafts per month')} AI drafts a month. ${PLANS_NOTE}`),
  ).toBeInTheDocument()
})

it('draws the same rainbow as the site icon', () => {
  const read = (...p: string[]) => fs.readFileSync(path.join(__dirname, '..', ...p), 'utf8')
  const icon = [...read('..', 'app', 'icon.svg').matchAll(/<path d="([^"]+)" stroke="(#[0-9a-f]{6})"/g)]
  expect(icon).toHaveLength(3)
  const { container } = render(<HomePage />)
  const arcs = [...container.querySelectorAll('.home-brand path')]
  expect(arcs.map((a) => a.getAttribute('d'))).toEqual(icon.map((m) => m[1]))
  icon.forEach((m, i) => expect(read('home.css')).toContain(`.${arcs[i].getAttribute('class')} { stroke: ${m[2]}; }`))
})

// Tracker row 137: this folder moves to a Cloudflare Worker, so it must stand on its own.
it('imports nothing from the rest of the app', () => {
  const dir = path.join(__dirname, '..')
  const files = fs.readdirSync(dir).filter((f) => /\.(ts|tsx|css)$/.test(f))
  expect(files).toEqual(expect.arrayContaining(['HomePage.tsx', 'home.css']))
  for (const f of files) {
    const src = fs.readFileSync(path.join(dir, f), 'utf8')
    const from = [...src.matchAll(/(?:from|import|require\(|@import)\s*\(?\s*['"]([^'"]+)['"]/g)].map((m) => m[1])
    for (const target of from) expect(target).toMatch(/^(react|next\/link|\.\/[^/]+)$/)
    expect(src).not.toMatch(/fetch\(|localStorage|process\.env|'use client'/)
  }
})

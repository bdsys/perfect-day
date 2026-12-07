/**
 * Row 99: which build is running. The deploy (scripts/nuc/40-update.sh) stamps the commit
 * and build time into the web image as PD_BUILD_SHA and PD_BUILD_TIME; dev builds have
 * neither. Read at request time by app/version/route.ts, shown by the footer.
 */
export type BuildInfo = { sha: string; time: string }

const SHA = /^[0-9a-f]{7,40}$/
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export function buildInfo(env: Record<string, string | undefined>): BuildInfo | null {
  const sha = (env.PD_BUILD_SHA ?? '').trim().toLowerCase()
  const time = (env.PD_BUILD_TIME ?? '').trim()
  if (!SHA.test(sha) || Number.isNaN(Date.parse(time)) || !/^\d{4}-\d{2}-\d{2}T/.test(time)) return null
  return { sha: sha.slice(0, 7), time }
}

/** "Version 7dd413f · 7 Dec 2026, 00:39 UTC" (always UTC, so every visitor sees the same). */
export function versionLine(info: BuildInfo): string {
  const d = new Date(info.time)
  const hh = String(d.getUTCHours()).padStart(2, '0')
  const mm = String(d.getUTCMinutes()).padStart(2, '0')
  return `Version ${info.sha} · ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}, ${hh}:${mm} UTC`
}

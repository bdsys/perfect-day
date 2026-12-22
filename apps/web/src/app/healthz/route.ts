// Row 81: the admin panel's "web answers" probe (apps/api/app/admin/sources.py). Its own path
// so the telemetry sampler can leave just this out (lib/telemetryConfig.ts, WEB_PROBE_PATH):
// polling must not drown real traffic. Answered when asked, never cached.
export const dynamic = 'force-dynamic'

export function GET() {
  return new Response('ok', { headers: { 'Cache-Control': 'no-store' } })
}

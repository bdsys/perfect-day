import { buildInfo } from '@/lib/buildInfo'

// Row 99: read when asked, not at build time, so the stamp in the image (set in the
// Dockerfile's last step) is what this answers; a rollback's older image answers its own.
export const dynamic = 'force-dynamic'

export function GET() {
  return Response.json(buildInfo(process.env), { headers: { 'Cache-Control': 'no-store' } })
}

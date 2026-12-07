'use client'
import { useEffect, useState } from 'react'
import { type BuildInfo, versionLine } from '@/lib/buildInfo'

/** Row 99: the deployed commit and time, from /version; nothing in dev or if it fails. */
export function DeployedVersion() {
  const [info, setInfo] = useState<BuildInfo | null>(null)

  useEffect(() => {
    let cancelled = false
    fetch('/version', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((body: BuildInfo | null) => {
        if (!cancelled && body && typeof body.sha === 'string' && typeof body.time === 'string') setInfo(body)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [])

  return info ? <p className="site-footer-version">{versionLine(info)}</p> : null
}

'use client'

import Link from 'next/link'
import { useAuth } from '@/lib/auth-context'

/** Row 111: the footer's "Contact the developers", for signed-in people only (the form needs an account). */
export function ContactLink() {
  const { user, loading } = useAuth()
  if (loading || !user) return null
  return (
    <p className="site-footer-contact">
      <Link href="/contact">Contact the developers</Link>
    </p>
  )
}

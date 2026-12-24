import type { Metadata } from 'next'
import Link from 'next/link'
import AppHeader from '@/components/AppHeader'

export const metadata: Metadata = { title: 'Page not found · Perfect Day' }

/**
 * Any address with no page behind it. One answer for "doesn't exist" and "not yours": saying
 * which would tell a stranger that something is there.
 */
export default function NotFound() {
  return (
    <>
      <AppHeader />
      <div className="page-container">
        <div className="page-header">
          <h1 className="page-title">We can&apos;t find that page</h1>
        </div>
        <p>The link may be old or mistyped, or the page may not be shared with you.</p>
        <p style={{ marginTop: '1rem' }}>
          <Link href="/">Go to the home page</Link>
        </p>
      </div>
    </>
  )
}

import type { Metadata } from 'next'
import { AuthProvider } from '@/lib/auth-context'
import { FeedSummaryProvider } from '@/lib/feed-summary'
import ThemeWatcher from '@/components/ThemeWatcher'
import { SiteFooter } from '@/components/SiteFooter'
import { SIGNED_IN_MARK_SCRIPT } from '@/lib/signedInMark'
import { THEME_SCRIPT } from '@/lib/themeScript'
import './globals.css'

export const metadata: Metadata = {
  title: 'Perfect Day',
  description: 'Your automated diary',
}

// No third-party script here: this layout wraps /p/{token}, whose URL is the secret.
// Google's sign-in script is loaded by GoogleSignInButton, on the pages that show it.
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // The scripts change <html> before React starts, so React must not call it a mismatch.
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
        <script dangerouslySetInnerHTML={{ __html: SIGNED_IN_MARK_SCRIPT }} />
      </head>
      <body>
        <ThemeWatcher />
        <AuthProvider footer={<SiteFooter />}>
          <FeedSummaryProvider>{children}</FeedSummaryProvider>
        </AuthProvider>
      </body>
    </html>
  )
}

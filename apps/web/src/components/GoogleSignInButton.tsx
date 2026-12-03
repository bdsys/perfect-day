'use client'

import Script from 'next/script'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTheme } from '@/lib/theme'

// Loaded here, not in the root layout, so pages whose URL is a secret (/p/{token})
// never load Google's script. Next loads a <Script> src once however often it mounts.
const GSI_SRC = 'https://accounts.google.com/gsi/client'

interface GoogleSignInButtonProps {
  onCredential: (idToken: string) => void
}

export default function GoogleSignInButton({ onCredential }: GoogleSignInButtonProps) {
  const clientId = process.env.NEXT_PUBLIC_GOOGLE_CLIENT_ID
  const divRef = useRef<HTMLDivElement>(null)
  const onCredentialRef = useRef(onCredential)
  const readyRef = useRef(false)
  const [ready, setReady] = useState(false)
  const { shown } = useTheme()
  useEffect(() => { onCredentialRef.current = onCredential }, [onCredential])

  // Sets Google up once window.google is there; true when it has.
  const trySetUp = useCallback((): boolean => {
    if (readyRef.current) return true
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const google = (window as any).google
    if (!clientId || !divRef.current || !google?.accounts?.id) return false
    google.accounts.id.initialize({
      client_id: clientId,
      callback: (response: { credential: string }) => {
        onCredentialRef.current(response.credential)
      },
    })
    readyRef.current = true
    setReady(true)
    return true
  }, [clientId])

  // Draws the button, and draws it again when the theme changes.
  useEffect(() => {
    const holder = divRef.current
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const google = (window as any).google
    if (!ready || !holder || !google?.accounts?.id) return
    holder.innerHTML = ''
    google.accounts.id.renderButton(holder, {
      type: 'standard',
      theme: shown === 'dark' ? 'filled_black' : 'outline',
      size: 'large',
      text: 'continue_with',
    })
  }, [ready, shown])

  useEffect(() => {
    if (!clientId) return

    // Poll for window.google too: onReady covers a load slower than this.
    const maxWaitMs = 3000
    const intervalMs = 100
    let elapsed = 0

    const timer = setInterval(() => {
      elapsed += intervalMs
      if (trySetUp() || elapsed >= maxWaitMs) clearInterval(timer)
    }, intervalMs)

    return () => clearInterval(timer)
  }, [clientId, trySetUp])

  if (!clientId) return null

  return (
    <>
      <Script src={GSI_SRC} strategy="afterInteractive" onReady={() => { trySetUp() }} />
      {/* Google's button is a page inside ours that doesn't know about dark. Without this,
          browsers paint a white box around it when our page is dark. */}
      <div ref={divRef} style={{ width: '100%', colorScheme: 'light' }} />
    </>
  )
}

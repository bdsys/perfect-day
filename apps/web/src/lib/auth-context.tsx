'use client'

import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { usePathname } from 'next/navigation'
import AiAgreementScreen from '@/components/AiAgreementScreen'
import OfflineScreen from '@/components/OfflineScreen'
import RestoreAccountScreen from '@/components/RestoreAccountScreen'
import {
  api,
  refreshAccessToken,
  setAccessToken,
  setAgreementHandler,
  setPendingDeletionHandler,
  type AgreementAsked,
  type UserProfile,
} from '@/lib/api'
import { forgetHere, syncPush } from '@/lib/push'
import { wasSignedIn } from '@/lib/signedInMark'
import { isTheme, setTheme } from '@/lib/theme'
import { useLatest } from '@/lib/useLatest'

interface AuthState {
  user: UserProfile | null
  loading: boolean
  /** Object URL of the profile photo; null unless the avatar is a photo */
  avatarUrl: string | null
  /** True when the account is within its deletion grace period */
  pendingDeletion: boolean
  login: (email: string, password: string) => Promise<void>
  register: (email: string, password: string, displayName?: string, next?: string) => Promise<void>
  logout: () => Promise<void>
  loginWithGoogle: (idToken: string) => Promise<void>
  /** Row 127: set a new password from the emailed link, signed in afterwards. */
  resetPassword: (token: string, password: string) => Promise<void>
  /** Looks at the account again, or takes what saving it has just answered. */
  refreshUser: (saved?: UserProfile) => Promise<void>
  restore: () => Promise<void>
}

const AuthContext = createContext<AuthState>({
  user: null,
  loading: true,
  avatarUrl: null,
  pendingDeletion: false,
  login: async () => {},
  register: async () => {},
  logout: async () => {},
  loginWithGoogle: async () => {},
  resetPassword: async () => {},
  refreshUser: async () => {},
  restore: async () => {},
})

/**
 * Row 112: pages a signed-in account may open before agreeing to the AI. The agreement
 * links to /ai, and guest links (/p/, /s/) are for other people, never the account's own.
 * /profile (Delete account), /export (take what is yours, row 159) and /contact let someone who would rather not agree leave or
 * ask first; none sends anything to the AI. The API refuses what these pages don't need
 * (row 133: apps/api/tests/unit/test_agreement_routes.py lists every route).
 */
// Row 127: the pages an email's link opens (/forgot, /unsubscribe, /confirm/, /reset/, /restore/)
// work for anyone, agreed or not: none sends anything to the AI.
const OPEN_WITHOUT_AGREEMENT = [
  '/', '/ai', '/privacy', '/terms', '/plans', '/login', '/register', '/profile', '/contact', '/forgot', '/unsubscribe', '/export',
]
const OPEN_PREFIXES_WITHOUT_AGREEMENT = ['/p/', '/s/', '/confirm/', '/reset/', '/restore/']

/** Row 159: the one page that somebody closing their account can still open. */
const EXPORT = '/export'

/** Row 143: the ones among them that read the same for anyone, so they stay when we can't ask who this is. */
const SAME_FOR_ANYONE = ['/ai', '/privacy', '/terms', '/plans', '/forgot', '/unsubscribe']
const SAME_FOR_ANYONE_PREFIXES = ['/p/', '/confirm/', '/reset/', '/restore/']

function isOneOf(pathname: string | null, pages: string[], prefixes: string[]): boolean {
  return pathname !== null && (pages.includes(pathname) || prefixes.some((p) => pathname.startsWith(p)))
}

/** Row 147: a friend link needs an account that has agreed, unlike the other /s/ links. The
 *  agreement comes first, on the same page, and then the link. */
const FRIEND_LINK = '/s/friend-'

function needsAgreement(pathname: string | null): boolean {
  if (pathname?.startsWith(FRIEND_LINK)) return true
  return !isOneOf(pathname, OPEN_WITHOUT_AGREEMENT, OPEN_PREFIXES_WITHOUT_AGREEMENT)
}

function needsToKnowWho(pathname: string | null): boolean {
  if (pathname === '/') return wasSignedIn()
  return !isOneOf(pathname, SAME_FOR_ANYONE, SAME_FOR_ANYONE_PREFIXES)
}

/**
 * Waits between asking again who is signed in. Short at first: the server takes a sign-in
 * cookie again for 30 s, so a dropped answer to the first try doesn't end the sign-in.
 */
const ASK_AGAIN_MS = [1_000, 2_000, 5_000, 10_000, 30_000]

/** Whether a failed request is still the server's answer, rather than a lost connection or a busy or restarting server. */
function isAnswer(e: unknown): boolean {
  const { status, message } = (e ?? {}) as { status?: number; message?: string }
  if (status === undefined) return message === 'unauthorized'
  return status < 500 && status !== 408 && status !== 429
}

/** Row 133: never agreed, or something changed that asks everyone again. */
function needsToAgree(user: UserProfile): boolean {
  return user.agreement_needed ?? !user.ai_agreed_at
}

function browserZone(): string | null {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || null
  } catch {
    return null
  }
}

/**
 * `footer` is drawn after the page, and after the restore screen too, inside this provider
 * so it can tell who is signed in (row 111's "Contact the developers").
 */
export function AuthProvider({ children, footer }: { children: React.ReactNode; footer?: React.ReactNode }) {
  const [user, setUser] = useState<UserProfile | null>(null)
  const [loading, setLoading] = useState(true)
  const [avatarUrl, setAvatarUrl] = useState<string | null>(null)
  // Row 143: couldn't ask who is signed in, and still trying. Not the same as signed out.
  const [unreachable, setUnreachable] = useState(false)
  const [signalled, setSignalled] = useState(false)
  const pathname = usePathname()
  const pathRef = useLatest(pathname)
  // Row 133: the API refused a page that was open already, and which page that was.
  const [asked, setAsked] = useState<(AgreementAsked & { path: string | null }) | null>(null)
  const askedRef = useLatest(asked)
  const userRef = useLatest(user)
  // The requests waiting for the answer.
  const waitingRef = useRef<((agreed: boolean) => void)[]>([])
  const urlRef = useRef<string | null>(null)
  const zoneSentFor = useRef<string | null>(null)

  const replaceAvatarUrl = useCallback((next: string | null) => {
    if (urlRef.current && urlRef.current !== next) URL.revokeObjectURL(urlRef.current)
    urlRef.current = next
    setAvatarUrl(next)
  }, [])

  const answerWaiting = useCallback((agreed: boolean) => {
    const waiting = waitingRef.current
    waitingRef.current = []
    waiting.forEach((answer) => answer(agreed))
  }, [])

  // Bumped by every applyProfile, logout and unmount: a result whose token is no
  // longer current is stale and is dropped (including its object URL).
  const tokenRef = useRef(0)
  const invalidate = useCallback(() => {
    tokenRef.current++
  }, [])

  // Take a freshly read profile: store it and sync the photo's object URL. The user and
  // the URL are set together, after the blob arrives.
  const applyProfile = useCallback(
    async (me: UserProfile | null) => {
      const token = ++tokenRef.current
      // The account's choice wins over the browser's, which then keeps it: signing out changes nothing.
      if (isTheme(me?.theme)) setTheme(me.theme)
      // Row 133: the agreement comes up over an open page, or has just been given there. That
      // page keeps the same `user`: many load again when it changes, over what was typed.
      const before = userRef.current
      const path = pathRef.current
      if (
        me && before?.id === me.id && !me.deletion_scheduled_for && !needsToAgree(before) && needsAgreement(path)
      ) {
        if (needsToAgree(me)) {
          setAsked({ version: me.agreement_version ?? 1, changes: me.agreement_changes ?? [], path })
          return
        }
        if (askedRef.current?.path === path) {
          setAsked(null)
          answerWaiting(true)
          return
        }
      }
      let url: string | null = null
      if (me?.avatar?.kind === 'photo') {
        try {
          const blob = await api.auth.avatar()
          if (token !== tokenRef.current) return
          url = URL.createObjectURL(blob)
        } catch {
          if (token !== tokenRef.current) return
        }
      }
      setUser(me)
      replaceAvatarUrl(url)
      if (!me || !needsToAgree(me)) {
        setAsked(null)
        answerWaiting(!!me)
      }
      // Row 127: the round-up's Saturday 09:00 is read in the browser's zone; tell the server once.
      const zone = browserZone()
      if (me && zone && me.time_zone !== zone && zoneSentFor.current !== me.id) {
        zoneSentFor.current = me.id
        api.auth.updateProfile({ time_zone: zone }).catch(() => {
          zoneSentFor.current = null
        })
      }
    },
    [answerWaiting, askedRef, pathRef, replaceAvatarUrl, userRef],
  )

  useEffect(() => {
    setPendingDeletionHandler(() => setSignalled(true))
    return () => {
      setPendingDeletionHandler(null)
      invalidate()
      if (urlRef.current) URL.revokeObjectURL(urlRef.current)
      urlRef.current = null
    }
  }, [invalidate])

  useEffect(() => {
    setAgreementHandler((next) => {
      const path = pathRef.current
      // Profile and the like stay open, so what they can't do fails there as usual.
      if (!needsAgreement(path)) return Promise.resolve(false)
      setAsked({ ...next, path })
      return new Promise((answer) => waitingRef.current.push(answer))
    })
    return () => setAgreementHandler(null)
  }, [pathRef])

  // Leaving the page gives up what it was waiting for.
  useEffect(() => () => answerWaiting(false), [pathname, answerWaiting])

  const askAgain = useRef<() => void>(() => {})
  const stopAsking = useRef<() => void>(() => {})

  // Who is signed in? Try to refresh on mount (may have a valid cookie), and keep asking until
  // the server answers: only its answer may lead to the sign-in page (row 143).
  useEffect(() => {
    let done = false
    let asking = false
    let failures = 0
    let timer: ReturnType<typeof setTimeout> | undefined

    function stop() {
      done = true
      clearTimeout(timer)
      window.removeEventListener('online', ask)
    }

    async function ask() {
      if (done || asking) return
      asking = true
      clearTimeout(timer)
      let answered = true
      try {
        const refreshed = await refreshAccessToken()
        if (refreshed === 'unreachable') {
          answered = false
        } else if (refreshed === 'ok' && !done) {
          const me = await api.auth.me()
          if (done) return
          void syncPush(me.id, { newSignIn: false })
          await applyProfile(me)
        }
      } catch (e) {
        answered = isAnswer(e)
      }
      asking = false
      if (done) return
      if (answered) stop()
      else timer = setTimeout(ask, ASK_AGAIN_MS[Math.min(failures++, ASK_AGAIN_MS.length - 1)])
      setUnreachable(!answered)
      setLoading(!answered)
    }

    askAgain.current = ask
    stopAsking.current = () => {
      stop()
      setUnreachable(false)
      setLoading(false)
    }
    window.addEventListener('online', ask)
    void ask()
    return stop
  }, [applyProfile])

  const refreshUser = useCallback(async (saved?: UserProfile) => {
    await applyProfile(saved ?? await api.auth.me())
  }, [applyProfile])

  const afterLogin = useCallback(async () => {
    stopAsking.current()
    setSignalled(false)
    const me = await api.auth.me()
    void syncPush(me.id, { newSignIn: true })
    await applyProfile(me)
  }, [applyProfile])

  const login = useCallback(
    async (email: string, password: string) => {
      const tokens = await api.auth.login(email, password)
      setAccessToken(tokens.access_token)
      await afterLogin()
    },
    [afterLogin],
  )

  const register = useCallback(
    async (email: string, password: string, displayName?: string, next?: string) => {
      const tokens = await api.auth.register(email, password, displayName, next)
      setAccessToken(tokens.access_token)
      await afterLogin()
    },
    [afterLogin],
  )

  const logout = useCallback(async () => {
    invalidate()
    await api.auth.logout() // ends this browser's phone notices on the server too
    forgetHere().catch(() => {})
    setAccessToken('')
    setSignalled(false)
    await applyProfile(null)
  }, [applyProfile, invalidate])

  const loginWithGoogle = useCallback(
    async (idToken: string) => {
      const tokens = await api.auth.socialGoogle(idToken)
      setAccessToken(tokens.access_token)
      await afterLogin()
    },
    [afterLogin],
  )

  const resetPassword = useCallback(
    async (token: string, password: string) => {
      const tokens = await api.auth.resetPassword(token, password)
      setAccessToken(tokens.access_token)
      await afterLogin()
    },
    [afterLogin],
  )

  const restore = useCallback(async () => {
    await api.auth.restoreAccount()
    setSignalled(false)
    await refreshUser()
  }, [refreshUser])

  const pendingDeletion = signalled || !!user?.deletion_scheduled_for
  // Rows 112 and 133: an account that has not agreed, or not to what changed since, sees the
  // agreement in place of any app page. One waiting to be deleted sees the restore screen first.
  const askedHere = asked !== null && asked.path === pathname
  const mustAgree = !!user && needsAgreement(pathname) && (needsToAgree(user) || askedHere)
  const agreement = askedHere
    ? asked
    : { version: user?.agreement_version ?? 1, changes: user?.agreement_changes ?? [] }
  // A page that was open when the question came stays, out of sight, with what was typed.
  const keptPage = mustAgree && askedHere
  const offline = unreachable && needsToKnowWho(pathname)

  return (
    <AuthContext.Provider
      value={{
        user,
        // A page that stays while we can't ask shows what it shows anyone.
        loading: loading && (!unreachable || offline),
        avatarUrl,
        pendingDeletion,
        login,
        register,
        logout,
        loginWithGoogle,
        resetPassword,
        refreshUser,
        restore,
      }}
    >
      {pendingDeletion && !(user && pathname === EXPORT) ? (
        <RestoreAccountScreen />
      ) : offline ? (
        <OfflineScreen onRetry={() => askAgain.current()} />
      ) : (
        <>
          {(!mustAgree || keptPage) && (
            <div style={{ display: mustAgree ? 'none' : 'contents' }}>{children}</div>
          )}
          {mustAgree && (
            <AiAgreementScreen
              key={agreement.version}
              version={agreement.version}
              changes={agreement.changes}
              keptPage={keptPage}
            />
          )}
        </>
      )}
      {footer}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  return useContext(AuthContext)
}

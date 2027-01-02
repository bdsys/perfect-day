'use client'

import { Suspense, useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import Avatar from '@/components/Avatar'
import { PhoneNoticesSwitch } from '@/components/PhoneNotices'
import ThemeChoice from '@/components/ThemeChoice'
import {
  api, ApiError, setAccessToken, type AvatarChoice, type AvatarIconName, type HandoverOption, type Integration, type KeptAvatar, type TemperatureUnit,
  type UserProfile,
} from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { AVATAR_ICONS, TONES } from '@/lib/avatarIcons'
import { useFeedSummary } from '@/lib/feed-summary'
import { googleStatusMessage } from '@/lib/googleStatus'
import { LAST_LOOKED_PROFILE_NOTE } from '@/lib/lastLooked'
import { navigateTo } from '@/lib/navigate'
import { useTheme } from '@/lib/theme'
import { useAccountTheme } from '@/lib/useAccountTheme'

const ICON_ERROR = "Couldn't save your icon. Try again."

function iconErrorMessage(e: unknown): string {
  if (e instanceof ApiError && e.code === 'avatar_limit') return 'You have 5 pictures. Delete one to upload another.'
  if (e instanceof ApiError && e.status === 413) return 'That photo is too large.'
  if (e instanceof ApiError && e.status === 415) return "That file isn't a photo we can use."
  return ICON_ERROR
}

type Notices = Required<Pick<UserProfile, 'notify_comments' | 'notify_reactions' | 'notify_diary' | 'notify_roundup' | 'notify_self_share'>>
const NOTICES: { field: keyof Notices; label: string }[] = [
  { field: 'notify_comments', label: 'Comments and replies' },
  { field: 'notify_reactions', label: 'Reactions' },
  { field: 'notify_diary', label: 'Diary notifications' },
  { field: 'notify_roundup', label: 'Weekly round-up' },
  { field: 'notify_self_share', label: 'Email before an entry shares itself' },
]
const noticesOf = (user: UserProfile | null): Notices => ({
  notify_comments: user?.notify_comments ?? true,
  notify_reactions: user?.notify_reactions ?? true,
  notify_diary: user?.notify_diary ?? true,
  notify_roundup: user?.notify_roundup ?? true,
  notify_self_share: user?.notify_self_share ?? true,
})

/** Plain-words list of the Google access granted; unknown scopes are not shown. */
function accessSummary(g: Integration): string {
  const names: string[] = []
  if (g.scopes_granted.some((s) => s.endsWith('calendar.readonly'))) names.push('Calendar')
  if (g.photos || g.scopes_granted.some((s) => s.endsWith('photospicker.mediaitems.readonly'))) names.push('Google Photos')
  return `Access: ${names.length ? names.join(', ') : 'none yet'}`
}

/** What Google sent the browser back with; reloads the connection after a successful connect. */
function GoogleResult({ onConnected }: { onConnected: () => void }) {
  const sp = useSearchParams()
  const status = sp.get('google')
  useEffect(() => {
    if (status === 'connected') onConnected()
  }, [status]) // eslint-disable-line react-hooks/exhaustive-deps
  const msg = googleStatusMessage({
    status,
    missing: sp.get('missing'),
    reason: sp.get('reason'),
    expected: sp.get('expected'),
    page: 'profile',
  })
  if (!msg) return null
  return <p className={msg.isError ? 'error-message' : 'success-message'} role={msg.isError ? 'alert' : 'status'}>{msg.text}</p>
}

export default function ProfilePage() {
  const { user, loading: authLoading, avatarUrl, refreshUser, logout } = useAuth()
  const { refresh: refreshCounts } = useFeedSummary()
  const router = useRouter()
  const [planName, setPlanName] = useState('')
  const [avatar, setAvatar] = useState<AvatarChoice | undefined>(user?.avatar)
  const [unit, setUnit] = useState<TemperatureUnit>(user?.temperature_unit ?? 'F')
  const [notices, setNotices] = useState(() => noticesOf(user))
  const [gifs, setGifs] = useState(user?.show_gifs ?? true)
  // A refreshed user (after a save, or signing in) resets the choices in this render.
  const [shownUser, setShownUser] = useState(user)
  if (user !== shownUser) {
    setShownUser(user)
    if (user) {
      setAvatar(user.avatar)
      setUnit(user.temperature_unit)
      setNotices(noticesOf(user))
      setGifs(user.show_gifs ?? true)
    }
  }
  const { theme } = useTheme()
  const { choose: chooseTheme, failed: themeFailed } = useAccountTheme()
  const [busy, setBusy] = useState<string | null>(null)
  // Row 94: kept pictures and their thumbnails (object URLs, revoked when replaced).
  const [kept, setKept] = useState<KeptAvatar[]>([])
  const [thumbs, setThumbs] = useState<Record<string, string>>({})
  const thumbsRef = useRef<Record<string, string>>({})
  const goneReloaded = useRef<Set<string>>(new Set())
  // Only the latest load counts, and none once the page has been left.
  const keptLoad = useRef(0)
  const left = useRef(false)
  const [keptFailed, setKeptFailed] = useState(false)
  const [iconError, setIconError] = useState('')
  const [unitError, setUnitError] = useState('')
  const [noticesError, setNoticesError] = useState('')
  const [gifsError, setGifsError] = useState('')
  const [google, setGoogle] = useState<Integration | null>(null)
  const [googleLoaded, setGoogleLoaded] = useState(false)
  const [googleError, setGoogleError] = useState('')
  const [sessionError, setSessionError] = useState('')
  const [confirming, setConfirming] = useState(false)
  const [confirmText, setConfirmText] = useState('')
  const [deleteError, setDeleteError] = useState('')
  // Shared diaries the owner can hand over instead of deleting; null until loaded.
  const [handoverOptions, setHandoverOptions] = useState<HandoverOption[] | null>(null)
  const [handoverFailed, setHandoverFailed] = useState(false)
  const [handovers, setHandovers] = useState<Record<string, string>>({})
  // Set when the server's record of the hand-over choice differs from what was sent.
  const [handoverLostSignIn, setHandoverLostSignIn] = useState<string | null>(null)

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [authLoading, user, router])

  useEffect(() => {
    if (!user) return
    api.auth.myPlan().then((p) => setPlanName(p.plan_name)).catch(() => {})
    loadGoogle()
  }, [user?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  // Opened in a new tab: the switch arrives after the browser has already looked for #gifs.
  useEffect(() => {
    if (user && !authLoading && window.location.hash === '#gifs') document.getElementById('gifs')?.scrollIntoView()
  }, [user?.id, authLoading]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!user) return
    void loadKept()
  }, [user?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    left.current = false
    return () => {
      left.current = true
      Object.values(thumbsRef.current).forEach((u) => URL.revokeObjectURL(u))
      thumbsRef.current = {}
    }
  }, [])

  async function loadKept() {
    if (left.current) return
    const mine = ++keptLoad.current
    const stale = () => left.current || mine !== keptLoad.current
    setKeptFailed(false)
    let list: KeptAvatar[]
    try {
      list = await api.auth.keptAvatars()
    } catch {
      // The row stays as it was; uploading and icons still work.
      if (!stale()) setKeptFailed(true)
      return
    }
    if (stale()) return
    setKept(list)
    const blobs: Record<string, Blob> = {}
    let gone = false
    let failed = false
    await Promise.all(
      list.map(async (k) => {
        if (thumbsRef.current[k.id]) return
        try {
          blobs[k.id] = await api.auth.keptAvatar(k.id)
        } catch (e) {
          // The server hides a picture whose file is gone: reload once to drop it.
          if (e instanceof ApiError && e.status === 404 && !goneReloaded.current.has(k.id)) {
            goneReloaded.current.add(k.id)
            gone = true
          } else {
            failed = true
          }
        }
      }),
    )
    // Object URLs only from here, in one go: a load that no longer counts makes none.
    if (stale()) return
    const next: Record<string, string> = {}
    for (const { id } of list) {
      if (thumbsRef.current[id]) next[id] = thumbsRef.current[id]
      else if (blobs[id]) next[id] = URL.createObjectURL(blobs[id])
    }
    Object.entries(thumbsRef.current).forEach(([id, u]) => {
      if (next[id] !== u) URL.revokeObjectURL(u)
    })
    thumbsRef.current = next
    setThumbs(next)
    setKeptFailed(failed)
    if (gone) await loadKept()
  }

  async function chooseKept(id: string) {
    if (busy) return
    setBusy('icon')
    setIconError('')
    try {
      await api.auth.useKeptAvatar(id)
      setAvatar({ kind: 'photo' })
      await refreshUser()
      await loadKept()
    } catch (e) {
      setIconError(iconErrorMessage(e))
    } finally {
      setBusy(null)
    }
  }

  async function deleteKept(id: string) {
    if (busy) return
    if (!window.confirm("Delete this picture? It can't be brought back.")) return
    setBusy('icon')
    setIconError('')
    try {
      await api.auth.deleteKeptAvatar(id)
      await refreshUser()
      await loadKept()
    } catch {
      setIconError("Couldn't delete that picture. Try again.")
    } finally {
      setBusy(null)
    }
  }

  async function loadGoogle() {
    try {
      const list = await api.integrations.list()
      setGoogle(list.find((i) => i.provider === 'google' && !i.revoked) ?? null)
    } catch {
      setGoogleError("Couldn't load your Google connection.")
    } finally {
      setGoogleLoaded(true)
    }
  }

  async function saveIcon(name: AvatarIconName | null) {
    if (busy) return
    setBusy('icon')
    setIconError('')
    try {
      await api.auth.updateProfile({ avatar_icon: name })
      setAvatar(name ? { kind: 'icon', name } : { kind: 'initial' })
      await refreshUser()
      await loadKept()
    } catch (e) {
      setIconError(iconErrorMessage(e))
    } finally {
      setBusy(null)
    }
  }

  async function saveNotices(field: keyof Notices, on: boolean) {
    const before = notices
    setNotices({ ...before, [field]: on })
    setBusy('notices')
    setNoticesError('')
    try {
      await api.auth.updateProfile({ [field]: on })
      void refreshCounts() // the bell's number
      await refreshUser()
    } catch {
      setNotices(before)
      setNoticesError("Couldn't save that. Try again.")
    } finally {
      setBusy(null)
    }
  }

  async function saveGifs(on: boolean) {
    setGifs(on)
    setBusy('gifs')
    setGifsError('')
    try {
      // What it answers is the account now: asking again could fail, and undo a choice that was saved.
      await refreshUser(await api.auth.updateProfile({ show_gifs: on }))
    } catch {
      setGifs(!on)
      setGifsError("Couldn't save that. Try again.")
    } finally {
      setBusy(null)
    }
  }

  async function upload(file: File) {
    setBusy('icon')
    setIconError('')
    try {
      await api.auth.uploadAvatar(file)
      setAvatar({ kind: 'photo' })
      await refreshUser()
      await loadKept()
    } catch (e) {
      setIconError(iconErrorMessage(e))
    } finally {
      setBusy(null)
    }
  }

  async function saveUnit(next: TemperatureUnit) {
    if (busy) return
    setBusy('unit')
    setUnitError('')
    try {
      await api.auth.updateProfile({ temperature_unit: next })
      setUnit(next)
      await refreshUser()
    } catch {
      setUnitError("Couldn't save your temperature setting. Try again.")
    } finally {
      setBusy(null)
    }
  }

  async function connectGoogle() {
    if (busy) return
    setBusy('google')
    setGoogleError('')
    try {
      const { url } = await api.integrations.getGoogleAuthUrl('calendar', '/profile')
      navigateTo(url)
    } catch (e) {
      // Row 133: this page is open before agreeing; connecting waits until after.
      setGoogleError(
        e instanceof ApiError && e.code === 'agreement_required'
          ? 'There’s something to agree to first. Open your diaries to see it.'
          : "Couldn't start the Google connection. Try again.",
      )
      setBusy(null)
    }
  }

  async function disconnectGoogle() {
    if (busy) return
    setBusy('google')
    setGoogleError('')
    try {
      await api.integrations.disconnectGoogle()
      await loadGoogle()
    } catch {
      setGoogleError("Couldn't disconnect Google. Try again.")
    } finally {
      setBusy(null)
    }
  }

  async function logOutEverywhere() {
    if (busy) return
    setBusy('sessions')
    setSessionError('')
    try {
      await api.auth.logoutAll()
    } catch {
      setSessionError("Couldn't log you out everywhere. Try again.")
      setBusy(null)
      return
    }
    try {
      await logout()
    } catch {
      // the server already revoked every session
    }
    navigateTo('/login')
  }

  useEffect(() => {
    if (!confirming) return
    let cancelled = false
    api.auth.handoverOptions()
      .then((o) => { if (!cancelled) setHandoverOptions(o) })
      .catch(() => { if (!cancelled) setHandoverFailed(true) })
    return () => { cancelled = true }
  }, [confirming])

  async function deleteAccount() {
    if (busy || confirmText !== 'DELETE' || handoverOptions === null) return
    setBusy('delete')
    setDeleteError('')
    try {
      const sent = handovers
      const { deletion_scheduled_for, handovers: recorded, restore_link_emailed } = await api.auth.deleteAccount(Object.keys(sent).length ? sent : undefined)
      const signIn = '/login?deleted=' + encodeURIComponent(deletion_scheduled_for) + (restore_link_emailed ? '&emailed=1' : '')
      // Not the context logout(): it clears `user`, and this page's signed-out effect would
      // router.replace('/login') and can drop ?deleted= (WebKit). navigateTo reloads the context.
      try {
        await api.auth.logout()
      } catch {
        // the server already revoked every session
      }
      setAccessToken('')
      // A proxy can drop a DELETE body. Then the account is scheduled without the choice.
      const echoed = recorded ?? {}
      const kept = Object.keys(sent).length === Object.keys(echoed).length
        && Object.entries(sent).every(([d, m]) => echoed[d] === m)
      if (!kept) {
        setHandoverLostSignIn(signIn)
        setBusy(null)
        return
      }
      navigateTo(signIn)
    } catch (e: unknown) {
      if (e instanceof ApiError && e.code === 'invalid_handover') {
        // Someone left after the choices loaded: show the current people, pick again.
        setHandovers({})
        setHandoverOptions(null)
        setDeleteError('Someone you chose no longer has access. Check your choices and try again.')
        api.auth.handoverOptions()
          .then(setHandoverOptions)
          .catch(() => setHandoverFailed(true))
      } else {
        setDeleteError("Couldn't delete your account. Try again.")
      }
      setBusy(null)
    }
  }

  if (authLoading || !user) return <div className="loading">Loading…</div>

  const chosenIcon = avatar?.kind === 'icon' ? avatar.name : null
  const iconBusy = busy === 'icon'

  return (
    <>
      <AppHeader back={{ href: '/diaries', label: '← Diaries' }} />
      <div className="page-container">
        <div className="page-header">
          <h1 className="page-title">Profile</h1>
        </div>

        <section className="card profile-section" aria-labelledby="who-h">
          <h2 id="who-h">Account</h2>
          <p>Signed in as {user.email}</p>
          <p>
            Plan: <span>{planName}</span> · <Link href="/plans">See plans</Link>
          </p>
          <p className="profile-helper">{LAST_LOOKED_PROFILE_NOTE}</p>
        </section>

        <section className="card profile-section" aria-labelledby="icon-h">
          <h2 id="icon-h">Your icon</h2>
          <div className="profile-row">
            <Avatar avatar={avatar} email={user.email} photoUrl={avatarUrl ?? null} size={72} />
            <label className="btn btn-secondary upload-label" htmlFor="avatar-file">
              Upload a photo
            </label>
            <input
              id="avatar-file"
              className="visually-hidden"
              type="file"
              accept="image/*"
              disabled={iconBusy}
              onChange={(e) => {
                const file = e.target.files?.[0]
                e.target.value = ''
                if (file) void upload(file)
              }}
            />
            <button type="button" className="btn btn-secondary" disabled={iconBusy} onClick={() => saveIcon(null)}>
              Use my initial
            </button>
          </div>
          {kept.length > 0 && (
            <div className="kept-pictures">
              <h3 className="kept-pictures-title">Your pictures</h3>
              <ul className="kept-list">
                {kept.map((k, i) => (
                  <li key={k.id} className="kept-item">
                    <button
                      type="button"
                      className="icon-choice"
                      aria-label={`Use picture ${i + 1}`}
                      aria-pressed={k.in_use}
                      disabled={iconBusy}
                      onClick={() => chooseKept(k.id)}
                    >
                      <span className="avatar" style={{ width: 44, height: 44 }}>
                        {thumbs[k.id] && (
                          // eslint-disable-next-line @next/next/no-img-element
                          <img src={thumbs[k.id]} alt="" width={44} height={44} />
                        )}
                      </span>
                    </button>
                    <button
                      type="button"
                      className="kept-delete"
                      aria-label={`Delete picture ${i + 1}`}
                      disabled={iconBusy}
                      onClick={() => deleteKept(k.id)}
                    >
                      ✕
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {keptFailed && (
            <p className="error-message" role="alert">
              Couldn&apos;t load your saved pictures.{' '}
              <button type="button" className="talk-link" onClick={() => void loadKept()}>Try again</button>
            </p>
          )}
          <div className="icon-grid">
            {AVATAR_ICONS.map(({ name, Icon, tone }) => (
              <button
                key={name}
                type="button"
                className="icon-choice"
                aria-label={name}
                aria-pressed={chosenIcon === name}
                disabled={iconBusy}
                onClick={() => saveIcon(name)}
              >
                <span
                  className="avatar"
                  style={{ width: 44, height: 44, backgroundColor: TONES[tone].bg, color: TONES[tone].fg }}
                >
                  <Icon aria-hidden="true" size={24} />
                </span>
              </button>
            ))}
          </div>
          {iconError && <p className="error-message" role="alert">{iconError}</p>}
        </section>

        <section className="card profile-section" aria-labelledby="appearance-h">
          <h2 id="appearance-h">Appearance</h2>
          <ThemeChoice labelledBy="appearance-h" value={theme} onChange={chooseTheme} />
          {themeFailed && <p className="error-message" role="alert">Couldn&apos;t save your appearance setting. Try again.</p>}
        </section>

        <section className="card profile-section" aria-labelledby="temp-h">
          <h2 id="temp-h">Temperature</h2>
          <div role="radiogroup" aria-labelledby="temp-h" className="profile-row">
            {(['F', 'C'] as const).map((u) => (
              <label key={u} style={{ display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
                <input
                  type="radio"
                  name="temperature-unit"
                  checked={unit === u}
                  disabled={busy === 'unit'}
                  onChange={() => saveUnit(u)}
                />
                {`° ${u}`}
              </label>
            ))}
          </div>
          <p className="profile-helper">Weather on your entries and in new AI drafts.</p>
          {unitError && <p className="error-message" role="alert">{unitError}</p>}
        </section>

        <section className="card profile-section" aria-labelledby="notices-h">
          <h2 id="notices-h">Notices</h2>
          {NOTICES.map(({ field, label }) => (
            <label key={field} className="switch-row">
              <span>{label}</span>
              <input
                type="checkbox"
                role="switch"
                className="switch"
                checked={notices[field]}
                disabled={busy === 'notices'}
                onChange={(e) => saveNotices(field, e.target.checked)}
              />
            </label>
          ))}
          <p className="profile-helper">
            Diary notifications tell you when a new draft is ready to look at, or a special day has no entry yet. Off
            means no notices. Comments and reactions still show on the entry, and drafts and special days in the diary.
          </p>
          {noticesError && <p className="error-message" role="alert">{noticesError}</p>}
          <PhoneNoticesSwitch />
        </section>

        <section id="gifs" className="card profile-section" aria-labelledby="gifs-h">
          <h2 id="gifs-h">GIFs</h2>
          <label className="switch-row">
            <span>Show GIFs automatically</span>
            <input
              type="checkbox"
              role="switch"
              className="switch"
              checked={gifs}
              disabled={busy === 'gifs'}
              onChange={(e) => saveGifs(e.target.checked)}
            />
          </label>
          <p className="profile-helper">
            GIFs in comments come from KLIPY, which sees the internet address and browser of whoever one is shown to.
            Off means a GIF waits until you tap it.
          </p>
          {gifsError && <p className="error-message" role="alert">{gifsError}</p>}
        </section>

        <section className="card profile-section" aria-labelledby="friends-h">
          <h2 id="friends-h">Friends and family</h2>
          <Link href="/profile/friends">Add people, or see who you can share with</Link>
        </section>

        <section className="card profile-section" aria-labelledby="special-days-h">
          <h2 id="special-days-h">Special days</h2>
          <Link href="/profile/special-days">Choose the days to suggest an entry for</Link>
        </section>

        <section className="card profile-section" aria-labelledby="google-h">
          <h2 id="google-h">Google</h2>
          <Suspense fallback={null}>
            <GoogleResult onConnected={loadGoogle} />
          </Suspense>
          {googleLoaded && (
            <div className="profile-row">
              {google ? (
                <>
                  <span>Connected{google.google_email ? ` as ${google.google_email}` : ''}</span>
                  <span>{accessSummary(google)}</span>
                  <button type="button" className="btn btn-secondary" disabled={busy === 'google'} onClick={disconnectGoogle}>
                    Disconnect Google
                  </button>
                </>
              ) : (
                <>
                  <span>Not connected</span>
                  <button type="button" className="btn btn-primary" disabled={busy === 'google'} onClick={connectGoogle}>
                    Connect Google
                  </button>
                </>
              )}
            </div>
          )}
          {googleError && <p className="error-message" role="alert">{googleError}</p>}
        </section>

        <section className="card profile-section" aria-labelledby="contact-h">
          <h2 id="contact-h">Questions or ideas?</h2>
          <Link href="/contact">Contact the developers</Link>
        </section>

        <section className="card profile-section" aria-labelledby="sessions-h">
          <h2 id="sessions-h">Sessions</h2>
          <button type="button" className="btn btn-secondary" disabled={busy === 'sessions'} onClick={logOutEverywhere}>
            Log out on all devices
          </button>
          {sessionError && <p className="error-message" role="alert">{sessionError}</p>}
        </section>

        <section className="card profile-section" aria-labelledby="export-h">
          <h2 id="export-h">Your data</h2>
          <Link href="/export">Download my data</Link>
        </section>

        <section className="card profile-section" aria-labelledby="delete-h">
          <h2 id="delete-h">Delete account</h2>
          <p>Your diaries, entries and photos are deleted after 7 days. Log in during those 7 days to undo it.</p>
          <p>We keep only a random number and the dates, so a restored backup can&apos;t bring your account back.</p>
          {handoverLostSignIn !== null ? (
            <div style={{ marginTop: '0.75rem' }}>
              <p className="error-message" role="alert">
                Your choice of who gets your shared diaries didn&apos;t save. Restore your account from the sign-in page and try again.
              </p>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => navigateTo(handoverLostSignIn)}
              >
                Go to sign-in
              </button>
            </div>
          ) : !confirming ? (
            <button type="button" className="btn btn-danger" style={{ marginTop: '0.75rem' }} onClick={() => { setHandoverOptions(null); setHandoverFailed(false); setHandovers({}); setConfirming(true) }}>
              Delete account…
            </button>
          ) : (
            <div style={{ marginTop: '0.75rem' }}>
              <p>Want a copy first? <Link href="/export">Download my data</Link></p>
              <label className="form-label" htmlFor="confirm-delete">Type DELETE to confirm</label>
              <input
                id="confirm-delete"
                type="text"
                value={confirmText}
                autoComplete="off"
                onChange={(e) => setConfirmText(e.target.value)}
              />
              {handoverFailed && <p className="error-message" role="alert">Couldn&apos;t load your shared diaries. Try again.</p>}
              {handoverOptions?.map((o) => (
                <fieldset key={o.diary_id} style={{ border: 'none', padding: 0, marginTop: '0.75rem' }}>
                  <legend>{o.diary_name} is shared with {o.members.map((m) => m.name).join(', ')}.</legend>
                  <label style={{ display: 'block' }}>
                    <input
                      type="radio"
                      name={`handover-${o.diary_id}`}
                      checked={!handovers[o.diary_id]}
                      onChange={() => setHandovers((h) => Object.fromEntries(Object.entries(h).filter(([k]) => k !== o.diary_id)))}
                    />{' '}
                    Delete it
                  </label>
                  {o.members.map((m) => (
                    <label key={m.user_id} style={{ display: 'block' }}>
                      <input
                        type="radio"
                        name={`handover-${o.diary_id}`}
                        checked={handovers[o.diary_id] === m.user_id}
                        onChange={() => setHandovers((h) => ({ ...h, [o.diary_id]: m.user_id }))}
                      />{' '}
                      Give it to {m.name}
                    </label>
                  ))}
                  {handovers[o.diary_id] && (
                    <p className="talk-note">They will see everything in it, drafts and “Just for us” entries too.</p>
                  )}
                </fieldset>
              ))}
              <div className="profile-row" style={{ marginTop: '0.75rem' }}>
                <button
                  type="button"
                  className="btn btn-danger"
                  disabled={confirmText !== 'DELETE' || busy === 'delete' || handoverOptions === null}
                  onClick={deleteAccount}
                >
                  Delete my account
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={busy === 'delete'}
                  onClick={() => { setConfirming(false); setConfirmText(''); setDeleteError(''); setHandovers({}) }}
                >
                  Cancel
                </button>
              </div>
              {deleteError && <p className="error-message" role="alert">{deleteError}</p>}
            </div>
          )}
        </section>
      </div>
    </>
  )
}

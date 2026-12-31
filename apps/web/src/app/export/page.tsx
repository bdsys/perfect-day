'use client'

import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useEffect, useState } from 'react'
import AppHeader from '@/components/AppHeader'
import { BrandLink } from '@/components/BrandLink'
import GoogleSignInButton from '@/components/GoogleSignInButton'
import { api, ApiError, type ExportFile, type ExportOverview } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { formatDeadline } from '@/lib/deadline'
import { formatFileSize } from '@/lib/plan'
import { plural } from '@/lib/talk'

const DATA: ExportFile = { name: 'Perfect Day data.zip', bytes: null, part: { kind: 'data' } }
const NOT_STARTED = 'The download didn’t start. Try again in a few minutes.'

const PROBLEMS: Record<string, string> = {
  download_running: 'Another download of yours is still running. Try again when it is done.',
  exports_busy: 'Others are downloading right now. Try again in a few minutes.',
  not_found: 'That file has changed. Reload this page and try again.',
}

const REFUSED: Record<string, string> = {
  wrong_password: 'That password isn’t right.',
  google_failed: 'Google sign-in failed. Try again.',
  other_google_account: 'That is another Google account. Use the one you sign in to Perfect Day with.',
}

/** Before a download: a device that was left signed in shouldn't give the whole diary away. */
function SignInAgain({ how, onProof, onCancel }: { how: 'password' | 'google'; onProof: (proof: string) => void; onCancel: () => void }) {
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function send(what: { password: string } | { id_token: string }) {
    setBusy(true)
    setError('')
    let proof: string
    try {
      proof = (await api.dataExport.signInAgain(what)).proof
    } catch (e: unknown) {
      const known = e instanceof ApiError ? (e.status === 429 ? 'Too many tries. Wait ten minutes and try again.' : REFUSED[e.code ?? '']) : undefined
      setError(known ?? 'That didn’t work. Try again.')
      setPassword('')
      setBusy(false)
      return
    }
    onProof(proof)
  }

  return (
    <form className="export-again" aria-labelledby="again-h" onSubmit={(e) => { e.preventDefault(); void send({ password }) }}>
      <h3 id="again-h">First, sign in again</h3>
      <p className="export-note">These files hold everything, so we check that it’s you. This lasts 15 minutes.</p>
      {how === 'google' ? (
        <GoogleSignInButton onCredential={(token) => void send({ id_token: token })} />
      ) : (
        <div className="form-field">
          <label className="form-label" htmlFor="again-password">Password</label>
          <input id="again-password" type="password" autoComplete="current-password" required autoFocus value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>
      )}
      {error && <p role="alert" className="error-message">{error}</p>}
      <div className="friend-picks">
        {how === 'password' && <button type="submit" className="btn btn-primary" disabled={busy}>Continue</button>}
        <button type="button" className="btn btn-secondary" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  )
}

/** Row 159: everything that is yours, in files. Also open while the account is being closed. */
export default function ExportPage() {
  const { user, loading: authLoading, pendingDeletion } = useAuth()
  const router = useRouter()
  const [found, setFound] = useState<ExportOverview | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [leftOut, setLeftOut] = useState<string[]>([]) // diaries, by id
  const [others, setOthers] = useState(true)
  const [drafts, setDrafts] = useState(true)
  const [account, setAccount] = useState(true)
  const [json, setJson] = useState(true)
  const [csv, setCsv] = useState(false)
  const [proof, setProof] = useState('') // only on this page: a reload asks again
  const [asking, setAsking] = useState<ExportFile | null>(null) // the file that waits for it
  const [busy, setBusy] = useState(false)
  const [started, setStarted] = useState<string | null>(null) // the file's name
  const [error, setError] = useState('')

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [authLoading, user, router])

  const userId = user?.id
  useEffect(() => {
    if (!userId) return
    let live = true
    api.dataExport.overview(drafts).then(
      (o) => { if (live) { setFound(o); setLoadFailed(false) } },
      () => { if (live) setLoadFailed(true) },
    )
    return () => { live = false }
  }, [userId, drafts, attempt])

  if (!user) return null

  const chosen = found?.diaries.filter((d) => !leftOut.includes(d.id)) ?? []
  const files: ExportFile[] = [
    ...(json || csv ? [DATA] : []),
    ...chosen.flatMap((d) => d.files),
    ...(others ? found?.other.files ?? [] : []),
  ]

  async function download(file: ExportFile, proof: string) {
    setError('')
    setStarted(null)
    setAsking(proof ? null : file)
    if (!proof) return
    setBusy(true)
    try {
      const { ticket } = await api.dataExport.ticket(file.part, {
        diary_ids: chosen.map((d) => d.id), other_photos: others, account, drafts, as_json: json, as_csv: csv,
      }, proof)
      setStarted(file.name)
      api.dataExport.fetchFile(ticket, () => { setStarted(null); setError(NOT_STARTED) })
    } catch (e: unknown) {
      const code = (e instanceof ApiError && e.code) || ''
      if (code === 'sign_in_again') setAsking(file)
      else setError(PROBLEMS[code] ?? NOT_STARTED)
    } finally {
      setBusy(false)
    }
  }

  const check = (label: string, note: string, on: boolean, set: (on: boolean) => void) => (
    <label className="export-choice">
      <input type="checkbox" checked={on} onChange={(e) => set(e.target.checked)} />
      <span>{label}{note && <> <span className="export-note">{note}</span></>}</span>
    </label>
  )

  return (
    <>
      {pendingDeletion ? <header className="container export-brand"><BrandLink /></header> : <AppHeader />}
      <main className="container export-page">
        <h1>Download my data</h1>
        {found?.deletes_on && (
          <p className="export-closing">
            Your account will be deleted on {formatDeadline(found.deletes_on)}. Downloading doesn’t change that.{' '}
            <Link href="/profile">Restore my account or sign out</Link>
          </p>
        )}
        {loadFailed ? (
          <div role="alert" className="error-message">
            Couldn’t load this.{' '}
            <button type="button" className="btn btn-secondary" onClick={() => setAttempt((n) => n + 1)}>Try again</button>
          </div>
        ) : !found ? (
          <p role="status">Loading…</p>
        ) : (
          <>
            <section className="card profile-section" aria-labelledby="what-h">
              <h2 id="what-h">What to include</h2>
              {found.diaries.map((d) => (
                <div key={d.id}>
                  {check(d.name, `${plural(d.entries, 'entry', 'entries')}, ${plural(d.photos, 'photo')}`, !leftOut.includes(d.id), (on) =>
                    setLeftOut((ids) => (on ? ids.filter((id) => id !== d.id) : [...ids, d.id])))}
                </div>
              ))}
              {found.other.photos > 0 && check('Your other photos', `${plural(found.other.photos, 'photo')}, not in a diary of yours`, others, setOthers)}
              {check('Drafts and “Just for us” entries', '', drafts, setDrafts)}
              {check('Your account', 'profile, settings, friends and family, your comments in other diaries', account, setAccount)}
              <fieldset className="export-kinds">
                <legend>Data for other programs</legend>
                {check('JSON', '', json, setJson)}
                {check('CSV', '', csv, setCsv)}
              </fieldset>
              <p className="export-note">JSON is one complete file. CSV opens in a spreadsheet.</p>
            </section>

            <section className="card profile-section" aria-labelledby="files-h">
              <h2 id="files-h">Your files</h2>
              {files.length === 0 ? (
                <p>Tick something to download.</p>
              ) : (
                <ul className="export-files" aria-labelledby="files-h">
                  {files.map((file) => (
                    <li key={file.name + JSON.stringify(file.part)}>
                      <span className="export-file-name">{file.name}</span>
                      <span className="export-note">{file.bytes ? formatFileSize(file.bytes) : 'small'}</span>
                      <button type="button" className="btn btn-secondary" aria-label={`Download ${file.name}`} disabled={busy} onClick={() => void download(file, proof)}>
                        Download
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              {asking && (
                <SignInAgain
                  key={asking.name}
                  how={found.sign_in_with}
                  onProof={(p) => { setProof(p); void download(asking, p) }}
                  onCancel={() => setAsking(null)}
                />
              )}
              <p role="status">{started && `${started} has started. Look in your browser’s downloads.`}</p>
              {error && <p role="alert" className="error-message">{error}</p>}
              {chosen.some((d) => d.files.length > 0) && (
                <p>To read a diary without Perfect Day, unpack its file and open “Open this.html”.</p>
              )}
              <p>One at a time. If a download breaks off, start that file again.</p>
              <p>These files hold your photos, where they were taken, and private entries. Keep them somewhere safe.</p>
              <p>
                Giving a file to somebody else? They can read everything in it
                {drafts ? ', also your drafts and “Just for us” entries. Untick those first.' : '.'} Your own photos still say where they were taken.
              </p>
            </section>

            <section className="card profile-section" aria-labelledby="not-h">
              <h2 id="not-h">What isn’t in it</h2>
              <ul className="export-not">
                <li>What is in Recently deleted. Restore it first if you want it.</li>
                <li>Photos that guests or friends sent you and that still wait in your Photo inbox. Add them to a diary first if you want them.</li>
                <li>When and where other people took their photos in your diaries.</li>
                <li>Diaries that others share with you. Your own photos and comments there are in it, while you can open the entry. Your reactions, gifts, party answers and tags there aren’t.</li>
                <li>The email addresses of people you share with, and what party guests wrote about food and allergies.</li>
              </ul>
            </section>
          </>
        )}
      </main>
    </>
  )
}

'use client'

/**
 * Row 111: a signed-in family writes to the developers. The message lands in the admin
 * panel's Mailbox; Andrew replies by email from pd@bdsys.net, outside Perfect Day.
 * Spec: docs/superpowers/specs/2026-12-15-developer-mailbox-design.md
 * Row 123: says which details go with the message (2026-12-19-mailbox-sender-details-design.md).
 */
import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import { api, ApiError } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'

const MAX = 5000
const COUNT_FROM = 500 // show what's left once fewer than this remain

export default function ContactPage() {
  const { user, loading } = useAuth()
  const router = useRouter()
  const [body, setBody] = useState('')
  const [email, setEmail] = useState('')
  const [emailTouched, setEmailTouched] = useState(false)
  const [sending, setSending] = useState(false)
  const [sent, setSent] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!loading && !user) router.replace(`/login?next=${encodeURIComponent('/contact')}`)
  }, [loading, user, router])

  // Prefill from the account until the person edits the field themselves.
  const shownEmail = emailTouched ? email : (user?.email ?? '')

  if (loading || !user) return null

  const left = MAX - body.length
  const canSend = body.trim().length > 0 && shownEmail.trim().length > 0 && !sending

  async function send(e: React.FormEvent) {
    e.preventDefault()
    if (!canSend) return
    setSending(true)
    setError('')
    setSent(false)
    try {
      await api.developerMessages.send(body.trim(), shownEmail.trim())
      setBody('')
      setSent(true)
    } catch (err: unknown) {
      if (err instanceof ApiError && err.code === 'too_many_messages') {
        setError("You've sent 3 messages today. Please try again tomorrow.")
      } else if (err instanceof ApiError && err.status === 422) {
        setError('Please check the email address.')
      } else {
        setError("Couldn't send. Please try again.")
      }
    } finally {
      setSending(false)
    }
  }

  return (
    <>
      <AppHeader back={{ href: '/diaries', label: '← Diaries' }} />
      <div className="page-container">
        <div className="page-header">
          <h1 className="page-title">Contact the developers</h1>
        </div>
        <form className="card profile-section" onSubmit={send}>
          <div className="form-field">
            <label className="form-label" htmlFor="contact-body">Message</label>
            <textarea
              id="contact-body"
              rows={8}
              maxLength={MAX}
              value={body}
              onChange={(e) => {
                setBody(e.target.value)
                setSent(false)
              }}
            />
            {left < COUNT_FROM && <p className="profile-helper">{left} characters left</p>}
          </div>
          <div className="form-field">
            <label className="form-label" htmlFor="contact-email">Your email for our reply</label>
            <input
              id="contact-email"
              type="email"
              maxLength={320}
              value={shownEmail}
              onChange={(e) => {
                setEmailTouched(true)
                setEmail(e.target.value)
              }}
            />
            <p className="profile-helper">We use this email only to reply to this message.</p>
          </div>
          <div className="form-group">
            <p className="profile-helper">
              We&apos;ll see your account details, browser, country and IP address with this message,
              to help us fix problems.
            </p>
          </div>
          <button type="submit" className="btn btn-primary" disabled={!canSend}>
            Send
          </button>
          {sent && <p className="success-message" role="status">Sent. We&apos;ll reply by email from pd@bdsys.net.</p>}
          {error && <p className="error-message" role="alert">{error}</p>}
        </form>
      </div>
    </>
  )
}

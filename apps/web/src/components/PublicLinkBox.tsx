'use client'

import { useState } from 'react'
import DisplayNameForm from '@/components/DisplayNameForm'
import { SendToFriends } from '@/components/SendToFriends'
import type { Person } from '@/lib/api'

interface Props {
  link: { path: string } | null
  /** The owner's name as people with the link see it. */
  sharedBy: string | null
  /** What the link opens, in words: "wish list" or "invitation". */
  noun: 'wish list' | 'invitation'
  busy: boolean
  readOnly: boolean
  onLinkOff: () => void
  onNewLink: () => void
  onError: (message: string) => void
  /** The friends told by name, and telling another (row 147). */
  sentTo: Person[]
  onSend: (friendId: string) => Promise<void>
  /** The owner only: saves their name; resolves true when it was saved. */
  onChangeName?: (name: string) => Promise<boolean>
}

/** The public link of a published wish list or invitation. Turning it off stays possible on a read-only diary. */
export default function PublicLinkBox({ link, sharedBy, noun, busy, readOnly, onLinkOff, onNewLink, onError, sentTo, onSend, onChangeName }: Props) {
  const [copied, setCopied] = useState(false)
  const [editingName, setEditingName] = useState(false)
  // Their bell looks the link up each time (row 147).
  const byName = sentTo.length > 0 ? ' Friends you sent it to by name find the new one in their bell.' : ''
  const url = link ? `${window.location.origin}${link.path}` : ''

  async function copy() {
    try {
      await navigator.clipboard.writeText(url)
      setCopied(true)
    } catch {
      onError("Couldn't copy the link. Select it and copy it by hand.")
    }
  }

  return (
    <section style={{ marginBottom: '1.5rem' }}>
      <h2>Link</h2>
      {link ? (
        <>
          <input type="text" readOnly value={url} aria-label={`${noun.charAt(0).toUpperCase()}${noun.slice(1)} link`} onFocus={(e) => e.target.select()} />
          {editingName && onChangeName ? (
            <DisplayNameForm
              initial={sharedBy ?? ''}
              submitLabel="Save name"
              busy={busy}
              onSubmit={async (name) => {
                if (await onChangeName(name)) setEditingName(false)
              }}
              onCancel={() => setEditingName(false)}
            />
          ) : (
            <p style={{ marginTop: '0.5rem' }}>
              {sharedBy
                ? `People with the link see: Shared by ${sharedBy}`
                : "People with the link don't see a name."}
              {onChangeName && (
                <>
                  {' '}
                  <button type="button" className="btn btn-secondary" onClick={() => setEditingName(true)} disabled={busy}>
                    Change
                  </button>
                </>
              )}
            </p>
          )}
          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
            <button type="button" className="btn btn-secondary" onClick={copy}>
              {copied ? 'Copied' : 'Copy link'}
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => {
              if (!window.confirm(`People with the link won't be able to open it any more. You can make a new link later, which you'll need to send again.${byName}`)) return
              setCopied(false)
              onLinkOff()
            }} disabled={busy}>
              Turn link off
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => {
              if (!window.confirm(`The old link stops working. You'll need to send the new link again.${byName}`)) return
              setCopied(false)
              onNewLink()
            }} disabled={busy || readOnly}>
              Make a new link
            </button>
          </div>
          <SendToFriends sentTo={sentTo} noun={noun} disabled={busy || readOnly} onSend={onSend} />
        </>
      ) : (
        <>
          <p>The link is off. Nobody can open the {noun} until you make a new one.</p>
          <button type="button" className="btn btn-secondary" onClick={onNewLink} disabled={busy || readOnly}>
            Make a new link
          </button>
        </>
      )}
    </section>
  )
}

'use client'

/** In place of a page that needs to know who you are, while the server can't be asked (row 143). */
export default function OfflineScreen({ onRetry }: { onRetry: () => void }) {
  return (
    <div className="container" style={{ maxWidth: 400, paddingTop: '4rem' }}>
      <div className="card">
        <h1 style={{ fontSize: '1.5rem', fontWeight: 700, marginBottom: '1rem' }}>Perfect Day</h1>
        <p role="status" style={{ marginBottom: '1.5rem' }}>
          We can&apos;t reach Perfect Day right now. Check your internet connection. We&apos;ll keep trying.
        </p>
        <button className="btn btn-primary" onClick={onRetry}>
          Try again
        </button>
      </div>
    </div>
  )
}

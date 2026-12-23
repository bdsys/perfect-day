import Link from 'next/link'
import './home.css'

/**
 * The public home page (tracker row 35). It stands on its own so that it can move to a
 * Cloudflare Worker with the new domain (row 137): see README.md here. Every claim must be
 * true of the running app; /ai and /privacy say the same things at length.
 *
 * `appUrl` is where the app lives, when that is not this site: "https://app.example.com".
 */
export function HomePage({ appUrl = '' }: { appUrl?: string }) {
  return (
    <div className="home">
      <header className="home-bar">
        <span className="home-brand">
          <Rainbow size={28} />
          Perfect Day
        </span>
        <Link href={`${appUrl}/login`}>Sign in</Link>
      </header>

      <main>
        <section className="home-hero">
          <h1>Your best days, automatically recorded and sharable to your closest family and friends</h1>
          <p>
            Perfect Day reads your Google Calendar and drafts a short diary entry about what you did. You add the
            photos, and the family you invite can read it.
          </p>
          <div className="home-buttons">
            <Link className="home-button home-button-main" href={`${appUrl}/register`}>Create an account</Link>
            <Link className="home-button" href={`${appUrl}/login`}>Sign in</Link>
          </div>
        </section>

        <figure className="home-example">
          <figcaption>Example</figcaption>
          <h2>A morning at the zoo</h2>
          <p className="home-example-day">Saturday, June 6 · Partly cloudy, 64°F</p>
          <p>Maya went to the zoo with Dad and Grandma this morning. They were there from 10 until noon.</p>
        </figure>

        <section>
          <h2>How it works</h2>
          <ol className="home-steps">
            <li>Connect your Google Calendar. We read it and never change it.</li>
            <li>Choose which events belong in the diary. A draft is written once the event is over.</li>
            <li>Read it, change what you like, add photos and publish. Nothing is published until you do.</li>
          </ol>
        </section>

        <section>
          <h2>Private on purpose</h2>
          <ul className="home-points">
            <li>Your diary is never public. You invite each person who reads it.</li>
            <li>The AI never sees your photos.</li>
            <li>The AI is told to use only the facts, not to make up feelings.</li>
            <li>Photos are encrypted before they’re stored.</li>
          </ul>
          <p className="home-links">
            <Link href="/ai">What we do with AI</Link>
            <Link href="/privacy">Privacy policy</Link>
          </p>
        </section>

        <section>
          <h2>What it costs</h2>
          <p>Free for one diary, with 5 AI drafts a month. Paid plans are coming soon.</p>
          <p className="home-links">
            <Link href="/plans">See the plans</Link>
          </p>
        </section>
      </main>
    </div>
  )
}

/** The same drawing as the site's icon (app/icon.svg); its colours are in home.css. */
function Rainbow({ size }: { size: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" strokeWidth={2} strokeLinecap="round" aria-hidden="true">
      <path d="M22 17a10 10 0 0 0-20 0" className="home-arc-outer" />
      <path d="M6 17a6 6 0 0 1 12 0" className="home-arc-middle" />
      <path d="M10 17a2 2 0 0 1 4 0" className="home-arc-inner" />
    </svg>
  )
}

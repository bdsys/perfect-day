import { ContactLink } from './ContactLink'
import { DeployedVersion } from './DeployedVersion'

/**
 * Row 87: a bit of fun branding at the foot of every page.
 *
 * The root layout puts it on /p/{token} and /s/{token} too, whose URL is the secret, so
 * the link never sends a referrer (next.config.js also sets no-referrer on those pages).
 * Row 99: the deployed version under it. Row 111: "Contact the developers" for signed-in people.
 */
export function SiteFooter() {
  return (
    <footer className="site-footer">
      <a
        href="https://www.andrewlass.com"
        target="_blank"
        rel="noopener noreferrer"
        referrerPolicy="no-referrer"
      >
        Made in Everett, Washington by curious and rambunctious people
      </a>
      <ContactLink />
      <DeployedVersion />
    </footer>
  )
}

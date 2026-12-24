import './home.css'

/** The same drawing as the site's icon (app/icon.svg); its colours are in home.css. */
export function Rainbow({ size }: { size: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" strokeWidth={2} strokeLinecap="round" aria-hidden="true">
      <path d="M22 17a10 10 0 0 0-20 0" className="home-arc-outer" />
      <path d="M6 17a6 6 0 0 1 12 0" className="home-arc-middle" />
      <path d="M10 17a2 2 0 0 1 4 0" className="home-arc-inner" />
    </svg>
  )
}

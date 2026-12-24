import Link from 'next/link'
import { Rainbow } from '@/home/Rainbow'

/** The logo above the sign-in and sign-up forms. It leads to the public home page. */
export function BrandLink() {
  return (
    <Link href="/" className="brand-link">
      <Rainbow size={34} />
      Perfect Day
    </Link>
  )
}

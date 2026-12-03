import GuestTheme from '@/components/GuestTheme'

/** Around every link-only page. */
export default function PublicLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      {children}
      <GuestTheme />
    </>
  )
}

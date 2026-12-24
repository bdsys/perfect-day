import Link from 'next/link'
import { formatListDate } from '@/lib/date'
import type { GuestPhotosWaiting } from '@/lib/api'

/** This diary's guest photos are waiting, and when the first is deleted. Opens the photo inbox on them. */
export default function GuestPhotosBanner({ diaryId, waiting }: { diaryId: string; waiting: GuestPhotosWaiting }) {
  const n = waiting.waiting
  return (
    <div role="status" className="card" style={{ marginBottom: '0.75rem', display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'center' }}>
      <span>
        {`${n} photo${n === 1 ? '' : 's'} from guests ${n === 1 ? 'is' : 'are'} waiting. The first is deleted ${formatListDate(waiting.first_delete_after)}.`}
      </span>
      <Link href={`/photo-inbox?diary=${diaryId}`}>Review</Link>
    </div>
  )
}

import Link from 'next/link'
import { formatListDate } from '@/lib/date'
import type { GuestPhotosWaiting } from '@/lib/api'

/** Nothing alerts the parent until notifications exist, so waiting guest photos show here. */
export default function GuestPhotosBanner({ diaryId, waiting }: { diaryId: string; waiting: GuestPhotosWaiting }) {
  const n = waiting.waiting
  return (
    <div role="status" className="card" style={{ marginBottom: '0.75rem', display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'center' }}>
      <span>
        {`${n} photo${n === 1 ? '' : 's'} from guests ${n === 1 ? 'is' : 'are'} waiting. The first is deleted ${formatListDate(waiting.first_delete_after)}.`}
      </span>
      <Link href={`/diaries/${diaryId}/guest-photos`}>Review</Link>
    </div>
  )
}

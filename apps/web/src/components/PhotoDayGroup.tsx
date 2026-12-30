import type { Photo } from '../lib/api'
import { formatDate } from '../lib/date'
import type { TileHandlers } from '../lib/usePhotoPress'
import { PhotoThumbnail } from './PhotoThumbnail'

interface Props {
  /** null: photos without a date */
  day: string | null
  /** Instead of the day's own name. */
  name?: string
  photos: Photo[]
  /** null: not selecting, so a tap opens the photo. */
  ticked: ReadonlySet<string> | null
  word: 'Select all' | 'Clear'
  wordDisabled?: boolean
  onWord: () => void
  isDisabled?: (id: string) => boolean
  onPhoto: (id: string) => void
  /** Long press and right click, where they do something. */
  press?: (id: string) => TileHandlers
  /** Their pictures come from Recently deleted. */
  deleted?: boolean
  /** How many of them go on paper; all of them if it isn't given. */
  print?: number
}

/** One day of photos: on an entry's picker (row 146) and on the Photos page (row 156). */
export function PhotoDayGroup({ day, name: given, photos, ticked, word, wordDisabled, onWord, isDisabled, onPhoto, press, deleted, print = photos.length }: Props) {
  const name = given ?? (day === null ? 'No date' : formatDate(day))
  return (
    <div role="group" aria-label={name} className={`photo-day${print === 0 ? ' no-print' : ''}`}>
      <div className="photo-day-head">
        <h4>{name}</h4>
        <button type="button" className="talk-link" aria-label={`${word}: ${name}`} disabled={wordDisabled} onClick={onWord}>
          {word}
        </button>
      </div>
      <ul className="photo-grid">
        {photos.map((p, i) => (
          <li key={p.id} data-photo-id={p.id} className={i < print ? undefined : 'no-print'}>
            <button
              type="button"
              className="photo-tick"
              aria-pressed={ticked ? ticked.has(p.id) : undefined}
              aria-label={`Photo ${i + 1} of ${photos.length}, ${name}`}
              disabled={isDisabled?.(p.id)}
              onClick={() => onPhoto(p.id)}
              {...press?.(p.id)}
            >
              <PhotoThumbnail photoId={p.id} alt="" className="thumbnail" deleted={deleted} print={i < print} />
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

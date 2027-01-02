'use client'

import { memo, useMemo, useRef, useState, type ReactNode } from 'react'
import Link from 'next/link'
import type { LibraryPhoto } from '../lib/api'
import { libraryDays, libraryMonths, PRINT_MAX, printedDays } from '../lib/photoDays'
import { usePrinting } from '../lib/printing'
import { useEscape } from '../lib/useEscape'
import { usePhotoPress, type TileHandlers } from '../lib/usePhotoPress'
import { useStable } from '../lib/useStable'
import { AddedToDraft } from './AddedToDraft'
import { AddLibraryPhotos, type AddedPhotos } from './AddLibraryPhotos'
import { ChangeDate } from './ChangeDate'
import { DeletePhotos } from './DeletePhotos'
import { DownloadPhotos } from './DownloadPhotos'
import { GoToMonth } from './GoToMonth'
import { PhotoDayGroup } from './PhotoDayGroup'
import { PhotoDetails } from './PhotoDetails'
import { PhotoLightbox } from './PhotoLightbox'
import { SendLibraryPhotos } from './SendLibraryPhotos'

interface Props {
  photos: LibraryPhoto[]
  /** Get the library again, after something changed it. */
  reload: () => Promise<void>
}

function added({ entryId, title, added: n, missing }: AddedPhotos): ReactNode {
  return (
    <>
      Added {n} photo{n === 1 ? '' : 's'} to <Link href={`/entries/${entryId}`}>{title ?? 'the new entry'}</Link>.
      {missing > 0 && ` ${missing} ${missing === 1 ? 'was' : 'were'} no longer in your library.`}
    </>
  )
}

type Filter = 'all' | 'loose' | 'undated'
const PASSES: Record<Filter, (p: LibraryPhoto) => boolean> = {
  all: () => true,
  loose: (p) => p.loose,
  undated: (p) => p.taken_at === null,
}

interface DayProps {
  day: string | null
  photos: LibraryPhoto[]
  /** The ids that are ticked, with a space between; null: not selecting. */
  ticks: string | null
  asking: boolean
  print: number | undefined
  onPhoto: (id: string) => void
  /** Ticks these, or with *clears* unticks them. */
  onWord: (ids: string[], clears: boolean) => void
  press: (id: string) => TileHandlers
}

/** Drawn again only when something of its own changes: a library can have thousands. */
const LibraryDay = memo(function LibraryDay({ day, photos, ticks, asking, print, onPhoto, onWord, press }: DayProps) {
  const ticked = ticks === null ? null : new Set(ticks.split(' '))
  const clears = photos.every((p) => ticked?.has(p.id))
  return (
    <PhotoDayGroup
      day={day}
      photos={photos}
      ticked={ticked}
      word={clears ? 'Clear' : 'Select all'}
      wordDisabled={asking}
      onWord={() => onWord(photos.map((p) => p.id), clears)}
      isDisabled={() => asking}
      onPhoto={onPhoto}
      press={press}
      print={print}
    />
  )
})

/** The library by day, and what can be done with several photos at once (row 156). */
export function PhotoLibrary({ photos, reload }: Props) {
  const [wanted, setWanted] = useState<Filter>('all')
  const loose = photos.filter(PASSES.loose).length
  const undated = photos.filter(PASSES.undated).length
  // The last one was dealt with: all of them again.
  const filter = (wanted === 'loose' && !loose) || (wanted === 'undated' && !undated) ? 'all' : wanted
  if (filter !== wanted) setWanted(filter) // or the old one would be back with the next such photo
  const days = useMemo(() => libraryDays(photos.filter(PASSES[filter])), [photos, filter])
  const all = useMemo(() => days.flatMap((d) => d.photos.map((p) => ({ photo: p, day: d.day }))), [days])
  const months = useMemo(() => libraryMonths(days), [days])
  const list = useRef<HTMLDivElement>(null)
  const [seen, setSeen] = useState('')
  const at = months.some((m) => m.key === seen) ? seen : (months[0]?.key ?? '')
  const printing = usePrinting()
  const paper = printing ? printedDays(months, at) : null
  const [openId, setOpenId] = useState<string | null>(null)
  const [ticks, setTicks] = useState<ReadonlySet<string> | null>(null) // null: not selecting
  const [asking, setAsking] = useState<'delete' | 'add' | 'send' | 'date' | 'download' | null>(null)
  const [done, setSaid] = useState<ReactNode>(null)
  const [failed, setFailed] = useState(false)
  // The entry they were just added to: it may share itself now (row 169).
  const [addedTo, setAddedTo] = useState<string | null>(null)
  const setDone = (said: ReactNode) => {
    setSaid(said)
    setAddedTo(null)
    setFailed(false)
  }
  // New entries that got no photo yet. Kept here, so that going back and trying again uses
  // the same one and doesn't leave an empty draft behind.
  const [made, setMade] = useState<ReadonlyMap<string, string>>(new Map())

  // In the order of the page, and only what is still there: another tab may have deleted some.
  const chosen = ticks ? all.filter((a) => ticks.has(a.photo.id)).map((a) => a.photo) : []
  const isChosen = new Set(chosen.map((p) => p.id))
  const selecting = ticks !== null

  function end() {
    setTicks(null)
    setAsking(null)
  }

  function show(next: Filter) {
    setWanted(next)
    // Nothing is deleted or sent that can't be seen.
    if (ticks) setTicks(new Set(chosen.filter(PASSES[next]).map((p) => p.id)))
  }

  const press = usePhotoPress(useStable((id: string) => {
    setDone(null)
    setTicks((cur) => new Set([...(cur ?? []), id]))
  }))

  const onPhoto = useStable((id: string) => {
    if (!selecting) return setOpenId(id)
    setTicks(isChosen.has(id) ? new Set([...isChosen].filter((c) => c !== id)) : new Set([...isChosen, id]))
  })

  const onWord = useStable((ids: string[], clears: boolean) => {
    setDone(null)
    const these = new Set(ids)
    setTicks(new Set(clears ? [...isChosen].filter((id) => !these.has(id)) : [...isChosen, ...ids]))
  })

  // An open question has its own Escape: back to here, and not while it is busy.
  useEscape(selecting && !asking ? end : null)

  async function finished(said: ReactNode) {
    end()
    setDone(said)
    await reload()
  }

  const openAt = all.findIndex((a) => a.photo.id === openId)
  if (openId !== null && openAt < 0) setOpenId(null) // or it would open again when it is back
  return (
    <>
      <p className="photo-lib-deleted">
        <Link href="/photos/deleted">Recently deleted</Link>
      </p>
      {/* "Go to" comes after "Select" here, so that Tab goes on from it to the photos. */}
      <div className={`photo-lib-tools${months.length > 1 ? ' photo-lib-tools-stays' : ''}`}>
        {photos.length > 0 && !selecting && (
          <button type="button" className="btn btn-secondary" onClick={() => { setDone(null); setTicks(new Set()) }}>
            Select
          </button>
        )}
        {months.length > 1 && <GoToMonth months={months} list={list} at={at} setAt={setSeen} />}
      </div>
      {photos.length === 0 && <p>No photos yet.</p>}
      {(loose > 0 || undated > 0) && (
        <div role="group" aria-label="Show" className="photo-filters">
          {([['all', 'All'], ['loose', `Not on an entry (${loose})`], ['undated', `No date (${undated})`]] as const)
            .filter(([key]) => key === 'all' || (key === 'loose' ? loose : undated) > 0)
            .map(([key, name]) => (
              <button key={key} type="button" className="btn btn-secondary" aria-pressed={filter === key} disabled={asking !== null} onClick={() => show(key)}>
                {name}
              </button>
            ))}
        </div>
      )}
      {paper && (
        <p className="print-only">
          {PRINT_MAX} of {all.length.toLocaleString()} photos, from {months.find((m) => m.key === at)!.name} on.
        </p>
      )}
      <div className="photo-lib" ref={list}>
        {months.map((month) => (
          <div key={month.key} data-month={month.key} className="photo-month">
            {month.days.map(({ day, photos: ofDay }) => (
              <LibraryDay
                key={day ?? 'none'}
                day={day}
                photos={ofDay}
                ticks={selecting ? ofDay.filter((p) => isChosen.has(p.id)).map((p) => p.id).join(' ') : null}
                asking={asking !== null}
                print={paper ? (paper.get(day ?? 'none') ?? 0) : undefined}
                onPhoto={onPhoto}
                onWord={onWord}
                press={press}
              />
            ))}
          </div>
        ))}
      </div>
      {done && !selecting && (
        <div className="photo-add-bar photo-lib-bar">
          <p key={String(failed)} role={failed ? 'alert' : 'status'} className={failed ? 'error-message' : 'success-message'}>
            {done}
          </p>
          {addedTo && <AddedToDraft key={addedTo} entryId={addedTo} />}
          <div className="photo-lib-actions">
            <button type="button" className="btn btn-secondary" onClick={() => setDone(null)}>
              Close
            </button>
          </div>
        </div>
      )}
      {selecting && (
        <div className="photo-add-bar photo-lib-bar">
          {asking === 'delete' ? (
            <DeletePhotos photos={chosen} onKeep={() => setAsking(null)} onDeleted={(said) => void finished(<>{said} You’ll find them in <Link href="/photos/deleted">Recently deleted</Link>.</>)} />
          ) : asking === 'add' ? (
            <AddLibraryPhotos
              photos={chosen}
              made={made}
              onMade={(key, id) => setMade((cur) => new Map(cur).set(key, id))}
              onBack={() => setAsking(null)}
              onSome={(ids) => {
                setTicks(new Set([...isChosen].filter((id) => !ids.includes(id))))
                void reload()
              }}
              onAdded={(to) => {
                setMade(new Map())
                void finished(added(to))
                setAddedTo(to.entryId)
              }}
            />
          ) : asking === 'date' ? (
            <ChangeDate photos={chosen} onBack={() => setAsking(null)} onChanged={(said) => void finished(said)} />
          ) : asking === 'download' ? (
            <DownloadPhotos photos={chosen} onBack={() => setAsking(null)} onDone={(said) => { end(); setDone(said) }} onProblem={(said) => { setDone(said); setFailed(true) }} />
          ) : asking === 'send' ? (
            <SendLibraryPhotos photos={chosen} onBack={() => setAsking(null)} onSent={(said) => void finished(said)} />
          ) : (
            <>
              <p aria-live="polite">{chosen.length === 0 ? 'Tap the photos you want' : `${chosen.length} selected`}</p>
              <div className="photo-lib-actions">
                <button type="button" className="btn btn-primary" disabled={chosen.length === 0} onClick={() => setAsking('add')}>
                  Add to entry
                </button>
                <button type="button" className="btn btn-secondary" disabled={chosen.length === 0} onClick={() => setAsking('send')}>
                  Send
                </button>
                <button type="button" className="btn btn-secondary" disabled={chosen.length === 0} onClick={() => setAsking('download')}>
                  Download
                </button>
                <button type="button" className="btn btn-secondary" disabled={chosen.length === 0} onClick={() => setAsking('date')}>
                  Change date
                </button>
                <button type="button" className="btn btn-danger" disabled={chosen.length === 0} onClick={() => setAsking('delete')}>
                  Delete
                </button>
                <button type="button" className="btn btn-secondary" onClick={end}>
                  Cancel
                </button>
              </div>
            </>
          )}
        </div>
      )}
      {openAt >= 0 && (
        <PhotoLightbox
          photoIds={all.map((a) => a.photo.id)}
          index={openAt}
          onIndexChange={(i) => setOpenId(all[i].photo.id)}
          onClose={() => setOpenId(null)}
          // Named after the day it was here, not in UTC.
          day={all[openAt].day}
          details={
            <PhotoDetails
              photo={all[openAt].photo}
              onChanged={(said) => {
                setDone(said) // for when the photo is closed, also by leaving the filter
                void reload()
              }}
            />
          }
        />
      )}
    </>
  )
}

'use client'

import { useMemo, useRef, useState, type ReactNode } from 'react'
import Link from 'next/link'
import type { LibraryPhoto } from '../lib/api'
import { libraryDays, libraryMonths } from '../lib/photoDays'
import { useEscape } from '../lib/useEscape'
import { usePhotoPress } from '../lib/usePhotoPress'
import { AddLibraryPhotos, type AddedPhotos } from './AddLibraryPhotos'
import { DeletePhotos } from './DeletePhotos'
import { GoToMonth } from './GoToMonth'
import { PhotoDayGroup } from './PhotoDayGroup'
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

/** The library by day, and what can be done with several photos at once (row 156). */
export function PhotoLibrary({ photos, reload }: Props) {
  const days = useMemo(() => libraryDays(photos), [photos])
  const all = useMemo(() => days.flatMap((d) => d.photos.map((p) => ({ photo: p, day: d.day }))), [days])
  const months = useMemo(() => libraryMonths(days), [days])
  const list = useRef<HTMLDivElement>(null)
  const [openId, setOpenId] = useState<string | null>(null)
  const [ticks, setTicks] = useState<ReadonlySet<string> | null>(null) // null: not selecting
  const [asking, setAsking] = useState<'delete' | 'add' | 'send' | null>(null)
  const [done, setDone] = useState<ReactNode>(null)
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

  const press = usePhotoPress((id) => {
    setDone(null)
    setTicks((cur) => new Set([...(cur ?? []), id]))
  })

  function onPhoto(id: string) {
    if (!selecting) return setOpenId(id)
    setTicks(isChosen.has(id) ? new Set([...isChosen].filter((c) => c !== id)) : new Set([...isChosen, id]))
  }

  // An open question has its own Escape: back to here, and not while it is busy.
  useEscape(selecting && !asking ? end : null)

  async function finished(said: ReactNode) {
    end()
    setDone(said)
    await reload()
  }

  const openAt = all.findIndex((a) => a.photo.id === openId)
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
        {months.length > 1 && <GoToMonth months={months} list={list} />}
      </div>
      {photos.length === 0 && <p>No photos yet.</p>}
      <div className="photo-lib" ref={list}>
        {months.map((month) => (
          <div key={month.key} data-month={month.key} className="photo-month">
            {month.days.map(({ day, photos: ofDay }) => {
              const clears = ofDay.every((p) => isChosen.has(p.id))
              return (
                <PhotoDayGroup
                  key={day ?? 'none'}
                  day={day}
                  photos={ofDay}
                  ticked={selecting ? isChosen : null}
                  word={clears ? 'Clear' : 'Select all'}
                  wordDisabled={asking !== null}
                  onWord={() => {
                    setDone(null)
                    const ids = new Set(ofDay.map((p) => p.id))
                    setTicks(clears ? new Set([...isChosen].filter((id) => !ids.has(id))) : new Set([...isChosen, ...ids]))
                  }}
                  isDisabled={() => asking !== null}
                  onPhoto={onPhoto}
                  press={press}
                />
              )
            })}
          </div>
        ))}
      </div>
      {done && !selecting && (
        <div className="photo-add-bar photo-lib-bar">
          <p role="status" className="success-message">
            {done}
          </p>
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
              }}
            />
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
        />
      )}
    </>
  )
}

'use client'

import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { api, type Entry, type GeocodeResult } from '@/lib/api'
import { limitMessage } from '@/lib/plan'
import { GeoNamesCredit } from './GeoNamesCredit'
import { OpenMeteoCredit } from './OpenMeteoCredit'
import { PlaceSearch } from './PlaceSearch'

interface Props {
  entry: Entry
  onUpdated: (entry: Entry) => void
  /** The diary is read-only on the plan: the API refuses changes. */
  readOnly?: boolean
}

/** "Mukilteo, Washington" in the US, "Paris, France" elsewhere — as the API names places. */
function placeName(place: GeocodeResult): string {
  const region = place.country === 'United States' ? place.admin1 : place.country
  return [place.name, region].filter(Boolean).join(', ')
}

function timeZones(current: string | null): string[] {
  const intl = Intl as unknown as { supportedValuesOf?: (key: string) => string[] }
  const zones = intl.supportedValuesOf?.('timeZone') ?? []
  return current && !zones.includes(current) ? [current, ...zones] : zones
}

// The worker works out the place and fetches weather after a change; look
// again a few times so the page doesn't show the new place beside old weather.
const CATCH_UP_MS = [2000, 5000, 10000]

/**
 * Where the entry happened, and (for editors) changing it, plus the
 * rarely-needed per-entry time zone under "Advanced" (item 24).
 */
// What to call a place that has coordinates but no name, by where it came from.
// A photo place has no label of its own: it shows only once its town is known (row 89).
const UNNAMED_PLACE: Record<Exclude<NonNullable<Entry['location']>['source'], 'photo' | null>, string> = {
  home: 'Home',
  event: 'From the event',
  parent: 'Your place',
}

/**
 * "Everett, Washington (From a photo)"; null while a photo place has no town yet (row 89), and
 * for an unnamed place whose source a viewer isn't told.
 */
function placeLine(location: NonNullable<Entry['location']>): string | null {
  if (location.source === null) return location.name
  if (location.source !== 'photo') return location.name ?? UNNAMED_PLACE[location.source]
  if (!location.name) return null
  const note = location.far ? 'From a photo; closest location found, further than 25 km away' : 'From a photo'
  return `${location.name} (${note})`
}

/** Where it happened, with the credits its source asks for. Nothing without a place to show. */
export function PlaceLine({ entry }: { entry: Entry }) {
  const line = entry.location ? placeLine(entry.location) : null
  if (!line) return null
  const hasWeather = (entry.enrichments ?? []).some((e) => e.kind === 'weather')
  return (
    <>
      <span data-testid="entry-place">📍 {line}</span>
      {entry.location?.source === 'photo' && <GeoNamesCredit />}
      {!hasWeather && <OpenMeteoCredit />}
    </>
  )
}

export function EntryPlace({ entry, onUpdated, readOnly = false }: Props) {
  const [editingPlace, setEditingPlace] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [catchUpRound, setCatchUpRound] = useState(0)
  const [catchingUp, setCatchingUp] = useState(false)
  const entryId = useRef(entry.id)
  const caughtUp = useEffectEvent((e: Entry) => onUpdated(e))

  useEffect(() => {
    if (catchUpRound === 0) return
    const timers = CATCH_UP_MS.map((ms, i) =>
      setTimeout(async () => {
        try {
          caughtUp(await api.entries.get(entryId.current))
        } catch {
          // the next look, or a reload, will catch up
        }
        if (i === CATCH_UP_MS.length - 1) setCatchingUp(false)
      }, ms),
    )
    return () => timers.forEach(clearTimeout)
  }, [catchUpRound])

  async function save(body: Parameters<typeof api.entries.patch>[1]) {
    setBusy(true)
    setError('')
    try {
      onUpdated(await api.entries.patch(entry.id, body))
      setEditingPlace(false)
      setCatchingUp(true)
      setCatchUpRound((n) => n + 1)
    } catch (e: unknown) {
      setError(limitMessage(e) ?? (e instanceof Error ? e.message : 'Could not save'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div style={{ margin: '0.25rem 0 0.75rem', fontSize: '0.875rem', color: 'var(--text-muted)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
        <PlaceLine entry={entry} />
        {catchingUp && <span>Updating the place and weather…</span>}
        {entry.can_edit && (
          <button
            type="button"
            className="btn btn-secondary"
            style={{ fontSize: '0.8rem', padding: '0.2rem 0.6rem' }}
            onClick={() => setEditingPlace((v) => !v)}
            disabled={busy || readOnly}
          >
            Edit location
          </button>
        )}
      </div>

      {editingPlace && (
        <div className="card" style={{ marginTop: '0.5rem' }}>
          <PlaceSearch
            label="Location"
            onSelect={(place) => save({ location: { name: placeName(place), lat: place.lat, lon: place.lon } })}
          />
          {entry.location?.source === 'parent' && (
            <button
              type="button"
              className="btn btn-secondary"
              style={{ marginTop: '0.5rem' }}
              onClick={() => save({ location: null })}
              disabled={busy}
            >
              Use automatic location
            </button>
          )}
        </div>
      )}

      {entry.can_edit && (
        <details style={{ marginTop: '0.5rem' }}>
          <summary style={{ cursor: 'pointer' }}>Advanced</summary>
          <div className="form-field" style={{ marginTop: '0.5rem' }}>
            <label className="form-label" htmlFor="entry-time-zone">Time zone</label>
            <select
              id="entry-time-zone"
              value={entry.tz_override ?? ''}
              onChange={(e) => save({ tz_override: e.target.value || null })}
              disabled={busy}
            >
              <option value="">Diary time zone</option>
              {timeZones(entry.tz_override).map((zone) => (
                <option key={zone} value={zone}>{zone}</option>
              ))}
            </select>
            <p style={{ fontSize: '0.8rem', marginTop: '0.25rem' }}>
              For a day in another time zone: event times show in that zone, and the date follows them.
            </p>
          </div>
        </details>
      )}

      {error && <p className="error-message" style={{ marginTop: '0.5rem' }}>{error}</p>}
    </div>
  )
}

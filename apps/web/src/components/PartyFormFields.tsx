'use client'

import type { Party, PartyFields, WishListSummary } from '@/lib/api'

export interface PartyFormValue {
  title: string
  party_date: string
  start_time: string
  end_time: string
  place: string
  /** Row 107: the street address, for guests' Get Directions. */
  address: string
  note: string
  rsvp_by: string
  /** '' = neither, 'none' = "No gifts, please", else a wish list's id. */
  gift: string
}

export const EMPTY_PARTY_FORM: PartyFormValue = {
  title: '', party_date: '', start_time: '', end_time: '', place: '', address: '', note: '', rsvp_by: '', gift: '',
}

export function partyToForm(p: Party): PartyFormValue {
  return {
    title: p.title,
    party_date: p.party_date,
    start_time: p.start_time.slice(0, 5),
    end_time: p.end_time ? p.end_time.slice(0, 5) : '',
    place: p.place ?? '',
    address: p.address ?? '',
    note: p.note ?? '',
    rsvp_by: p.rsvp_by ?? '',
    gift: p.no_gifts ? 'none' : (p.wish_list?.id ?? ''),
  }
}

/**
 * The API body for the form. With `gifts` false the gift fields are left out: the create form has
 * no picker, and an unchanged choice is never re-sent (the API re-checks a list on every send).
 */
export function formToBody(v: PartyFormValue, gifts: boolean): PartyFields & { title: string; party_date: string; start_time: string } {
  const body = {
    title: v.title.trim(),
    party_date: v.party_date,
    start_time: v.start_time,
    end_time: v.end_time || null,
    place: v.place.trim() || null,
    address: v.address.trim() || null,
    note: v.note.trim() || null,
    rsvp_by: v.rsvp_by || null,
  }
  if (!gifts) return body
  // Never both: a list and no_gifts together is refused.
  return { ...body, wish_list_id: v.gift && v.gift !== 'none' ? v.gift : null, no_gifts: v.gift === 'none' }
}

export function partyFormReady(v: PartyFormValue): boolean {
  return v.title.trim() !== '' && v.party_date !== '' && v.start_time !== ''
}

interface Props {
  value: PartyFormValue
  onChange: (v: PartyFormValue) => void
  /** The diary's wish lists. Only published ones are offered; omit to hide the picker. */
  wishLists?: WishListSummary[]
  /** The list the party has now. If it was unpublished since, it is still shown, and says so. */
  attached?: { id: string; title: string } | null
}

export default function PartyFormFields({ value, onChange, wishLists, attached }: Props) {
  const set = (k: keyof PartyFormValue) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
    onChange({ ...value, [k]: e.target.value })
  const options = (wishLists ?? [])
    .filter((l) => l.status === 'published')
    .map((l) => ({ id: l.id, label: l.title }))
  if (attached && !options.some((o) => o.id === attached.id)) {
    options.push({ id: attached.id, label: `${attached.title} (not published, so guests don't see it)` })
  }
  return (
    <>
      <label>
        Title
        <input type="text" required maxLength={120} value={value.title} onChange={set('title')} />
      </label>
      <label>
        Date
        <input type="date" required value={value.party_date} onChange={set('party_date')} />
      </label>
      <label>
        Starts
        <input type="time" required value={value.start_time} onChange={set('start_time')} />
      </label>
      <label>
        Ends (optional)
        <input type="time" value={value.end_time} onChange={set('end_time')} />
      </label>
      <label>
        Place (optional)
        <input type="text" maxLength={300} placeholder="Jump Zone" value={value.place} onChange={set('place')} />
      </label>
      <label>
        Address (optional)
        <input
          type="text"
          maxLength={300}
          autoComplete="street-address"
          placeholder="123 Main St, Seattle"
          value={value.address}
          onChange={set('address')}
        />
      </label>
      <label>
        Note (optional)
        <textarea maxLength={500} rows={2} value={value.note} onChange={set('note')} />
      </label>
      <label>
        RSVP by (optional)
        <input type="date" value={value.rsvp_by} onChange={set('rsvp_by')} />
      </label>
      {wishLists && (
        <label>
          Gifts
          <select value={value.gift} onChange={set('gift')}>
            <option value="">Neither</option>
            <option value="none">No gifts, please</option>
            {options.map((o) => (
              <option key={o.id} value={o.id}>{o.label}</option>
            ))}
          </select>
        </label>
      )}
    </>
  )
}

import { ApiError } from '../api'
import { partyErrorMessage, PARTY_ERROR_COPY } from '../partyErrors'

describe('partyErrorMessage', () => {
  it('gives a plain sentence for every known code, never the code', () => {
    for (const code of [
      'party_full', 'rsvp_closed', 'party_not_published', 'invalid_rsvp', 'invalid_name',
      'invalid_times', 'gifts_conflict', 'wish_list_not_published', 'wish_list_not_in_diary', 'rsvp_not_found',
    ]) {
      const msg = partyErrorMessage(new ApiError(409, code, code))
      expect(msg).toBe(PARTY_ERROR_COPY[code])
      expect(msg).not.toContain('_')
    }
  })

  it('prefers extra copy, then the fallback', () => {
    expect(partyErrorMessage(new ApiError(404, 'not_found', 'not_found'), 'x', { not_found: 'Gone' })).toBe('Gone')
    expect(partyErrorMessage(new ApiError(500, 'weird', 'weird'), 'Oops')).toBe('Oops')
    expect(partyErrorMessage(new Error('boom'))).toBe('Something went wrong')
  })
})

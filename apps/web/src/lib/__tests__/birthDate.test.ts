import { ApiError } from '@/lib/api'
import { birthDateMessage, birthDateRange } from '@/lib/birthDate'

it('says why the API refused a birth date, and nothing for other errors', () => {
  expect(birthDateMessage(new ApiError(422, 'birth_date_in_future', 'birth_date_in_future'))).toMatch(/after today/)
  expect(birthDateMessage(new ApiError(422, 'birth_date_too_old', 'birth_date_too_old'))).toMatch(/too long ago/)
  expect(birthDateMessage(new ApiError(422, 'incomplete_location', 'incomplete_location'))).toBeNull()
  expect(birthDateMessage(new ApiError(500, 'x', 'toString'))).toBeNull()
  expect(birthDateMessage(new Error('offline'))).toBeNull()
})

it('takes the last 100 years, up to today where the parent is', () => {
  expect(birthDateRange(new Date(2026, 0, 5, 23, 59))).toEqual({ min: '1926-01-05', max: '2026-01-05' })
})

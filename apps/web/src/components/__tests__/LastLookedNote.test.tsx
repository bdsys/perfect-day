import { fireEvent, render, screen } from '@testing-library/react'
import { LastLookedNote } from '../LastLookedNote'

beforeEach(() => localStorage.clear())

it('says it until OK, then never again in this browser', () => {
  const { unmount } = render(<LastLookedNote />)
  expect(screen.getByText(/they may see roughly when you last looked at it/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'OK' }))
  expect(screen.queryByText(/last looked/)).not.toBeInTheDocument()
  unmount()
  render(<LastLookedNote />)
  expect(screen.queryByText(/last looked/)).not.toBeInTheDocument()
})

it('goes away on OK where the browser keeps nothing', () => {
  const set = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('no storage') })
  render(<LastLookedNote />)
  fireEvent.click(screen.getByRole('button', { name: 'OK' }))
  expect(screen.queryByText(/last looked/)).not.toBeInTheDocument()
  set.mockRestore()
})

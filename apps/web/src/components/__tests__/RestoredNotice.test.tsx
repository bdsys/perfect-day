import { fireEvent, render, screen } from '@testing-library/react'
import RestoredNotice from '../RestoredNotice'

beforeEach(() => localStorage.clear())

describe('RestoredNotice', () => {
  it('names the day we went back to, and what to check', () => {
    render(<RestoredNotice night="2026-12-22" />)
    expect(screen.getByRole('status')).toHaveTextContent(
      'We had to go back to our copy from Tuesday, December 22. Anything you added or changed after that is gone. If you deleted something that day, please check it.',
    )
  })

  it('says nothing when there was no restore, or against an older API', () => {
    expect(render(<RestoredNotice night={null} />).container).toBeEmptyDOMElement()
    expect(render(<RestoredNotice />).container).toBeEmptyDOMElement()
  })

  it('stays closed in this browser, until another restore', () => {
    const first = render(<RestoredNotice night="2026-12-22" />)
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    expect(first.container).toBeEmptyDOMElement()
    first.unmount()
    expect(render(<RestoredNotice night="2026-12-22" />).container).toBeEmptyDOMElement()
    render(<RestoredNotice night="2027-01-05" />)
    expect(screen.getByRole('status')).toHaveTextContent('Tuesday, January 5')
  })
})

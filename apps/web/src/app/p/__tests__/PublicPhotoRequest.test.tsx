import { render, screen } from '@testing-library/react'
import PublicPhotoRequest from '../[token]/PublicPhotoRequest'

beforeEach(() => {
  localStorage.clear()
  global.fetch = jest.fn() as unknown as typeof fetch
})

describe('PublicPhotoRequest', () => {
  it('PublicPhotoRequest_renders_heading_and_day', () => {
    render(<PublicPhotoRequest token="tok" initial={{ day: '2026-03-14', shared_by: 'Sam' }} />)
    expect(screen.getByRole('heading', { level: 1, name: 'Sam asked for your photos' })).toBeInTheDocument()
    expect(screen.getByText('From Sat 14 Mar')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Add your photos' })).toBeInTheDocument()
    expect(screen.getByLabelText('Choose photos')).toBeInTheDocument()
  })

  it('falls back without a name', () => {
    render(<PublicPhotoRequest token="tok" initial={{ day: '2026-03-14', shared_by: null }} />)
    expect(screen.getByRole('heading', { level: 1, name: "You've been asked for your photos" })).toBeInTheDocument()
    expect(screen.getByText(/Only the family who asked/)).toBeInTheDocument()
  })
})

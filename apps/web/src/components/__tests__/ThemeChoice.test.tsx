import { fireEvent, render, screen } from '@testing-library/react'
import ThemeChoice from '../ThemeChoice'

const draw = (value: 'system' | 'light' | 'dark', onChange = jest.fn()) => {
  render(<><h2 id="h">Appearance</h2><ThemeChoice labelledBy="h" value={value} onChange={onChange} /></>)
  return onChange
}

it('offers the three choices under its heading', () => {
  draw('system')
  expect(screen.getByRole('radiogroup', { name: 'Appearance' })).toBeInTheDocument()
  expect(screen.getAllByRole('radio').map((r) => r.closest('label')!.textContent)).toEqual(['Match my device', 'Light', 'Dark'])
})

it.each([['system', 'Match my device'], ['light', 'Light'], ['dark', 'Dark']] as const)('marks %s as chosen', (value, label) => {
  draw(value)
  expect(screen.getByLabelText(label)).toBeChecked()
  expect(screen.getAllByRole('radio', { checked: true })).toHaveLength(1)
})

it('reports a new choice', () => {
  const onChange = draw('system')
  fireEvent.click(screen.getByLabelText('Dark'))
  expect(onChange).toHaveBeenCalledWith('dark')
})

it('two on one page do not share a group', () => {
  render(<><h2 id="a">A</h2><ThemeChoice labelledBy="a" value="dark" onChange={jest.fn()} /><h2 id="b">B</h2><ThemeChoice labelledBy="b" value="light" onChange={jest.fn()} /></>)
  expect(screen.getAllByRole('radio', { checked: true })).toHaveLength(2)
})

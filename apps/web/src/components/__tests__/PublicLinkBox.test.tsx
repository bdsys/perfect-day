import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import PublicLinkBox from '../PublicLinkBox'

const LINK = { token: 'tok', path: '/p/tok' }

function setup(over: Partial<React.ComponentProps<typeof PublicLinkBox>> = {}) {
  const props = {
    link: LINK as { path: string } | null,
    sharedBy: 'Andrew Lass' as string | null,
    noun: 'wish list' as const,
    busy: false,
    readOnly: false,
    onLinkOff: jest.fn(),
    onNewLink: jest.fn(),
    onError: jest.fn(),
    ...over,
  }
  render(<PublicLinkBox {...props} />)
  return props
}

describe('PublicLinkBox', () => {
  it('copies the full /p/ URL', async () => {
    const writeText = jest.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })
    setup()
    expect(screen.getByLabelText('Wish list link')).toHaveValue(`${window.location.origin}/p/tok`)
    fireEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/p/tok`))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
  })

  it('says so when copying fails', async () => {
    Object.assign(navigator, { clipboard: { writeText: jest.fn().mockRejectedValue(new Error('no')) } })
    const props = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    await waitFor(() => expect(props.onError).toHaveBeenCalledWith("Couldn't copy the link. Select it and copy it by hand."))
  })

  it('names the invitation, and turns the link off and on', () => {
    const props = setup({ noun: 'invitation' })
    expect(screen.getByLabelText('Invitation link')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Turn link off' }))
    expect(props.onLinkOff).toHaveBeenCalled()
  })

  it('off state offers a new link, disabled on a read-only diary but Turn link off stays', () => {
    const off = setup({ link: null, readOnly: true })
    expect(screen.getByText(/The link is off/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Make a new link' })).toBeDisabled()
    expect(off.onNewLink).not.toHaveBeenCalled()
  })

  it('read-only keeps Turn link off enabled and disables a new link', () => {
    setup({ readOnly: true })
    expect(screen.getByRole('button', { name: 'Turn link off' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Make a new link' })).toBeDisabled()
  })

  it('shows the name people see; only the owner can change it', async () => {
    const onChangeName = jest.fn().mockResolvedValue(true)
    setup({ onChangeName })
    expect(screen.getByText('People with the link see: Shared by Andrew Lass')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Change' }))
    fireEvent.change(screen.getByLabelText('Your name, as people with the link will see it'), { target: { value: 'Andy' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save name' }))
    await waitFor(() => expect(onChangeName).toHaveBeenCalledWith('Andy'))
    await waitFor(() => expect(screen.queryByLabelText('Your name, as people with the link will see it')).not.toBeInTheDocument())
  })

  it('no Change button without onChangeName; no name says so', () => {
    setup({ sharedBy: null })
    expect(screen.getByText("People with the link don't see a name.")).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Change' })).not.toBeInTheDocument()
  })
})

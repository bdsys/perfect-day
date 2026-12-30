/**
 * The browser fetches a file itself, so it can be larger than the page's memory. A form and
 * not an address, because addresses are logged. From a hidden frame, so this page never
 * moves: uploads go on, and nothing asks "Leave site?".
 *
 * A download shows nothing in the frame. Anything it does show means there was no file.
 */
export function postForFile(url: string, fields: Record<string, string>, onProblem: () => void): void {
  document.getElementById('file-frame')?.remove()
  const frame = document.createElement('iframe')
  frame.id = frame.name = 'file-frame'
  frame.hidden = true
  frame.title = 'Download'
  frame.addEventListener('load', () => {
    try {
      if (frame.contentWindow?.location.href === 'about:blank') return // its own empty start
    } catch {
      // Another site's page, which can't be read: the API's answer.
    }
    onProblem()
  })
  const form = document.createElement('form')
  form.method = 'POST'
  form.action = url
  form.target = frame.name
  form.hidden = true
  for (const [name, value] of Object.entries(fields)) {
    const field = document.createElement('input')
    field.type = 'hidden'
    field.name = name
    field.value = value
    form.append(field)
  }
  document.body.append(frame, form)
  form.submit()
  form.remove()
}

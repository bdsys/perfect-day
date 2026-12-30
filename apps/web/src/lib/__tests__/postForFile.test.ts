import { postForFile } from '../postForFile'

const submit = jest.spyOn(HTMLFormElement.prototype, 'submit')
let sent: { action: string; method: string; target: string; fields: [string, FormDataEntryValue][] }[]

beforeEach(() => {
  sent = []
  submit.mockImplementation(function (this: HTMLFormElement) {
    sent.push({ action: this.action, method: this.method, target: this.target, fields: [...new FormData(this)] })
  })
})
afterEach(() => { document.body.innerHTML = '' })

const frame = () => document.querySelector('iframe')!
function loads(href: string | null) {
  Object.defineProperty(frame(), 'contentWindow', {
    configurable: true,
    get: () => ({ get location() { if (href === null) throw new Error('another site'); return { href } } }),
  })
  frame().dispatchEvent(new Event('load'))
}

it('sends a form from a hidden frame, so this page never moves', () => {
  postForFile('http://api/file', { ticket: 'secret' }, jest.fn())
  expect(sent).toEqual([{ action: 'http://api/file', method: 'post', target: frame().name, fields: [['ticket', 'secret']] }])
  expect(frame()).toHaveAttribute('hidden')
  expect(frame().getAttribute('src')).toBeNull()
  expect(document.querySelector('form')).toBeNull()
  expect(document.body.innerHTML).not.toContain('secret')
})

it('a frame that shows something got no file; an empty one says nothing', () => {
  const onProblem = jest.fn()
  postForFile('http://api/file', {}, onProblem)
  loads('about:blank')
  expect(onProblem).not.toHaveBeenCalled()
  loads(null)
  expect(onProblem).toHaveBeenCalledTimes(1)
})

it('the next one takes the place of the last', () => {
  postForFile('http://api/file', {}, jest.fn())
  postForFile('http://api/file', {}, jest.fn())
  expect(document.querySelectorAll('iframe')).toHaveLength(1)
})

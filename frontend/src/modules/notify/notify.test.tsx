import { act, screen } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import { chat, message } from '../../testing/chats'
import { settled } from '../../testing/server'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'
import { unseen } from '../../chat/open'
import { startTelling, tell, when, type When } from './tell'

const window = withWindow()
let shown: Notice[]
class Notice extends EventTarget {
  static permission: NotificationPermission = 'granted'
  static answer: NotificationPermission = 'granted'
  static requestPermission = async () => (Notice.permission = Notice.answer)
  close = () => {}
  title: string
  options: NotificationOptions
  constructor(title: string, options: NotificationOptions) {
    super()
    ;[this.title, this.options] = [title, options]
    shown.push(this)
  }
}

let isFront: boolean
beforeEach(() => {
  shown = []
  isFront = false
  Notice.permission = Notice.answer = 'granted'
  vi.stubGlobal('Notification', Notice)
  vi.spyOn(document, 'hasFocus').mockImplementation(() => isFront)
})

/** Long enough for another window to answer that somebody is looking at it. */
const wait = () => act(() => new Promise(resolve => setTimeout(resolve, 300)))

async function askAndWait(...reply: string[]) {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Beans?{Enter}')
  await talk.ends(reply.map(words))
  await wait()
  return user
}

test('a reply that nobody watched is announced with its first words', async () => {
  when.set('away')
  await askAndWait('**Late** in [May](https://a.example).')
  expect(shown.map(({ title, options }) => [title, options.body])).toEqual([[expect.any(String), 'Late in May.']])
})

test('nothing is announced to somebody who is looking', async () => {
  when.set('away')
  isFront = true
  await askAndWait('Late in May.')
  expect(shown).toEqual([])
})

test.each<[When, NotificationPermission]>([
  ['never', 'granted'],
  ['always', 'denied'],
])('nothing is announced with "%s" while the browser says %s', async (choice, permission) => {
  when.set(choice)
  Notice.permission = permission
  await askAndWait('Late in May.')
  expect(shown).toEqual([])
})

test('a window in front of this one takes care of it', async () => {
  when.set('away')
  const other = new BroadcastChannel('podium')
  other.addEventListener('message', ({ data }) => 'whoIsInFront' in data && other.postMessage({ inFront: data.whoIsInFront }))
  await askAndWait('Late in May.')
  expect(shown).toEqual([])
  other.close()
})

test('a click on it leads to the chat', async () => {
  when.set('always')
  window.server.on('GET /chats/{chat_id}', { chat: chat('c7'), messages: [message('q', null)], run_id: null })
  await window.visit('/')
  await act(() => tell('c7', 'A tool asks to run.'))
  await act(async () => void shown[0]!.dispatchEvent(new Event('click')))
  await act(settled)
  expect(location.pathname).toBe('/c/c7')
})

test('switching it on asks the browser first, and says when it refuses', async () => {
  Notice.permission = 'default'
  Notice.answer = 'denied'
  const user = await window.visit('/settings/general')
  const select = await screen.findByRole<HTMLSelectElement>('combobox', { name: 'Tell me when a reply is done' })
  expect(select.value).toBe('never')
  await user.selectOptions(select, 'While I am elsewhere')
  expect(await screen.findByText(/Your browser does not let Podium notify you/)).toBeTruthy()
  expect([select.value, when.get()]).toEqual(['never', 'never'])
  Notice.answer = 'granted'
  await user.selectOptions(select, 'While I am elsewhere')
  expect([select.value, when.get()]).toEqual(['away', 'away'])
})

test('the count on the icon goes when notifications are switched off', () => {
  const icon = { setAppBadge: vi.fn(async () => {}), clearAppBadge: vi.fn(async () => {}) }
  vi.stubGlobal('navigator', Object.assign(Object.create(navigator), icon))
  const stop = startTelling()
  unseen.set(['c1', 'c2'])
  expect(icon.setAppBadge).toHaveBeenLastCalledWith(2)
  icon.clearAppBadge.mockClear()
  stop()
  expect(icon.clearAppBadge).toHaveBeenCalledOnce()
  unseen.set([])
})

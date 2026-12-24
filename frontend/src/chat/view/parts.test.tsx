import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import type { Part } from '../../api/types'
import { me } from '../../core/me'
import { modules, register } from '../../core/registry'
import { Parser } from '../../markdown/parser'
import { message } from '../../testing/chats'
import { signInAs } from '../../testing/people'
import { hostOf, Links, parts, PartView } from './parts'

afterEach(() => {
  vi.restoreAllMocks()
  modules.set([])
  me.set(null)
})

const written = (text: string) => ({ type: 'text' as const, text, step: 0 })

test('a text that cannot be drawn is still there to be read', () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  const read = vi.spyOn(Parser.prototype, 'read').mockImplementation(() => {
    throw new RangeError('Maximum call stack size exceeded')
  })
  const reply = message('r1', 'q1')
  const { rerender } = render(<PartView part={written('**Bold** words')} message={reply} isLive />)
  screen.getByText('**Bold** words')
  read.mockRestore()
  rerender(<PartView part={written('**Bold** words again')} message={reply} isLive />)
  expect(screen.getByText('Bold').tagName).toBe('STRONG')
})

/** One piece of a message, drawn the way every chat draws it. */
function showPart(part: Part): void {
  signInAs()
  register({ id: 'pieces', name: 'Pieces', about: '', fixed: true, fills: { part: parts } })
  render(<PartView part={part} message={message('r1', 'q1')} isLive={false} />)
}
const file = (more: Partial<Extract<Part, { type: 'file' }>> = {}): Part => ({ type: 'file', file_id: 'f1', name: 'beans.pdf', mime: 'application/pdf', kind: 'pdf', size: 2000, ...more })

test('a file is a card with its name and size, and opens with a click', async () => {
  const open = vi.spyOn(globalThis, 'open').mockReturnValue(null)
  showPart(file())
  const card = screen.getByRole('button')
  expect(card.textContent).toBe('beans.pdf2 KB')
  await userEvent.click(card)
  expect(open).toHaveBeenCalledWith('/api/files/f1/content?key=key', '_blank', 'noopener')
})

test('a picture is shown itself, and one without a name still has words for it', () => {
  showPart(file({ kind: 'image', mime: 'image/png', name: '' }))
  expect(screen.getByRole('img', { name: 'Picture' }).getAttribute('src')).toBe('/api/files/f1/content?key=key')
})

test('what can be done with a picture stands on it, by its name', async () => {
  const run = vi.fn()
  signInAs()
  register({
    id: 'pieces',
    name: 'Pieces',
    about: '',
    fixed: true,
    fills: {
      part: parts,
      pictureAction: [
        { id: 'frame', name: 'Frame it', icon: 'star', run },
        { id: 'sell', name: 'Sell it', icon: 'star', when: () => false, run },
      ],
    },
  })
  render(<PartView part={file({ kind: 'image', mime: 'image/png', name: 'fox.png' })} message={message('r1', 'q1')} isLive={false} />)
  await userEvent.click(screen.getByRole('button', { name: 'Frame it' }))
  expect(run.mock.calls).toEqual([[{ id: 'f1', name: 'fox.png' }]])
  expect(screen.queryByRole('button', { name: 'Sell it' })).toBeNull()
})

test('the sources of a reply are counted, and listed when somebody opens them', async () => {
  showPart({ type: 'sources', items: [{ url: 'https://www.beans.example/may', title: 'Beans in May' }, { url: 'https://kale.example/', title: '' }] })
  expect(screen.queryByRole('link')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: '2 sources' }))
  expect(screen.getAllByRole('listitem').map(item => item.textContent)).toEqual(['Beans in May beans.example', 'https://kale.example/ kale.example'])
})

test('a reply with an empty list of sources says nothing about them', () => {
  showPart({ type: 'sources', items: [] })
  expect(document.body.textContent).toBe('')
})

test('only addresses of the web can be followed', () => {
  render(<Links items={[{ url: 'javascript:alert(1)', title: 'Trap' }, { url: 'HTTPS://beans.example', title: 'Beans' }]} />)
  expect(screen.getAllByRole('link').map(link => link.textContent)).toEqual(['Beans'])
  expect(screen.getByText('Trap').getAttribute('href')).toBeNull()
})

test('the name of a site stands without www, and an address nobody can read has none', () => {
  expect(['https://www.beans.example:8080/may', 'https://news.beans.example', 'beans'].map(hostOf)).toEqual(['beans.example', 'news.beans.example', ''])
})

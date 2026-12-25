import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import { openPanel, panel } from '../core/layout'
import { chat, MODEL } from '../testing/chats'
import { signInAs } from '../testing/people'
import { settled, withServer } from '../testing/server'
import { connection } from '../testing/window'
import { useOnPage } from './on-page'
import { chatOf, current, unseen } from './open'

const held = withServer()
beforeEach(() => {
  signInAs()
  held.server
    .on('GET /connections', [connection()])
    .on('GET /chats/{chat_id}', ({ path }) => ({ chat: chat(path.split('/').at(-1)!), messages: [], run_id: null }))
})

test('the chat on the page is the one that shortcuts mean, has a model, and counts as seen', async () => {
  unseen.set(['p1', 'p2'])
  const { result, unmount } = renderHook(() => useOnPage(chatOf('p1')))
  await act(settled)
  expect(current.get()).toBe(chatOf('p1'))
  expect(result.current.offers).toHaveLength(1)
  expect(chatOf('p1').composer.state.get().models).toEqual([{ model: MODEL, effort: null }])
  expect(unseen.get()).toEqual(['p2'])
  unmount()
  expect(current.get()).toBeNull()
  expect(chatOf('p1').isShown).toBe(false)
})

test('with another chat the panel closes, because it shows something of the one before', async () => {
  const { rerender } = renderHook(({ id }) => useOnPage(chatOf(id)), { initialProps: { id: 'p1' } })
  openPanel('file', 'f1')
  rerender({ id: 'p2' })
  await act(settled)
  expect(panel.get()).toBeNull()
  expect(current.get()).toBe(chatOf('p2'))
  expect(chatOf('p1').isShown).toBe(false)
})

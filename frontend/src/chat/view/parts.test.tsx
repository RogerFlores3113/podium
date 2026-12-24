import { render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { Parser } from '../../markdown/parser'
import { message } from '../../testing/chats'
import { PartView } from './parts'

afterEach(() => void vi.restoreAllMocks())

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

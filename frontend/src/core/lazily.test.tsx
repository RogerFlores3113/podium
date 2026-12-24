import { render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { lazily } from './lazily'

test('a view is loaded when it is first shown, once, and gets its props', async () => {
  const load = vi.fn(async () => ({ name }: { name: string }) => <p>Hello {name}</p>)
  const View = lazily(load)
  expect(load).not.toHaveBeenCalled()
  const { container } = render(<View name="Ada" />)
  expect(container.textContent).toBe('')
  expect((await screen.findByText('Hello Ada')).tagName).toBe('P')
  render(<View name="Bo" />)
  expect(await screen.findByText('Hello Bo')).toBeTruthy()
  expect(load).toHaveBeenCalledOnce()
})

import { fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { chooseFiles } from '../testing/files'
import { pickFiles } from './pick'

const input = () => document.querySelector<HTMLInputElement>('input[type=file]')

test('chosen files come back, and nothing is left on the page', async () => {
  const picked = pickFiles({ accept: '.md', multiple: true })
  expect(input()).toMatchObject({ accept: '.md', multiple: true })
  await chooseFiles(userEvent.setup(), new File([''], 'a.md'), new File([''], 'b.md'))
  expect((await picked).map(({ name }) => name)).toEqual(['a.md', 'b.md'])
  expect(input()).toBeNull()
})

test('closing the window without choosing gives nothing', async () => {
  const picked = pickFiles()
  fireEvent(input()!, new Event('cancel'))
  expect(await picked).toEqual([])
  expect(input()).toBeNull()
})

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { MenuButton } from './menu'
import { Toolbar } from './toolbar'

const bar = (names: string[], off = '') => (
  <>
    <Toolbar label="Message">
      {names.map(name => <button key={name} type="button" disabled={name === off}>{name}</button>)}
    </Toolbar>
    <button type="button">After</button>
  </>
)
const focused = () => document.activeElement?.textContent

test('arrow keys move between the buttons and round at the ends', async () => {
  render(bar(['Copy', 'Edit', 'More']))
  await userEvent.tab()
  const seen = [focused()]
  for (const key of ['ArrowRight', 'End', 'ArrowRight', 'ArrowLeft', 'Home']) {
    await userEvent.keyboard(`{${key}}`)
    seen.push(focused())
  }
  expect(seen).toEqual(['Copy', 'Edit', 'More', 'Copy', 'More', 'Copy'])
})

test('Tab leaves the bar at once and comes back to the button used last', async () => {
  render(bar(['Copy', 'Edit', 'More']))
  await userEvent.tab()
  await userEvent.keyboard('{ArrowRight}')
  await userEvent.tab()
  expect(focused()).toBe('After')
  await userEvent.tab({ shift: true })
  expect(focused()).toBe('Edit')
})

test('a button that cannot be used is passed over', async () => {
  render(bar(['Copy', 'Edit', 'More'], 'Edit'))
  await userEvent.tab()
  await userEvent.keyboard('{ArrowRight}')
  expect(focused()).toBe('More')
})

test('Tab still finds the bar when the button used last is gone', async () => {
  const { rerender } = render(bar(['Copy', 'Edit', 'More']))
  await userEvent.click(screen.getByRole('button', { name: 'More' }))
  rerender(bar(['Copy', 'Edit']))
  screen.getByRole('button', { name: 'After' }).focus()
  await userEvent.tab({ shift: true })
  expect(focused()).toBe('Edit')
})

test('the arrows of an open menu belong to the menu', async () => {
  const run = () => {}
  render(
    <Toolbar label="Message">
      <button type="button">Copy</button>
      <MenuButton label="More" items={() => [{ name: 'Branch', run }, { name: 'Save', run }]} />
    </Toolbar>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'More' }))
  await userEvent.keyboard('{End}')
  expect(focused()).toBe('Save')
  await userEvent.keyboard('{ArrowRight}')
  expect(focused()).toBe('Save')
})

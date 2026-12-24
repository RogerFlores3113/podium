import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { signInAs, someone } from '../testing/people'
import type { Theme } from './module'
import { me } from './me'
import { modules, register } from './registry'
import { recall } from './store'
import { inCss, shownTheme, startTheme } from './theme'

const page = document.documentElement
const system = Object.assign(new EventTarget(), { matches: false })
const theme = (id: string, dark = false, more: Partial<Theme> = {}): Theme => ({ id, name: id, dark, ...more })
const plum = theme('plum', true, { tokens: { '--bg': '#1c1420' } })
const shipped = [theme('podium'), theme('sunset'), theme('podium-dark', true), theme('forest', true)]
const add = (id: string, ...themes: Theme[]) => register({ id, name: id, about: '', fills: { theme: themes } })
const choose = (choice: object) => signInAs(someone({ ui: { theme: choice } }))
const nightfall = (isDark: boolean) => {
  system.matches = isDark
  system.dispatchEvent(new Event('change'))
}

let stop = () => {}
beforeEach(() => {
  vi.stubGlobal('matchMedia', () => system)
  system.matches = false
  page.dataset.theme = 'podium'
  add('appearance', ...shipped)
})
afterEach(() => {
  stop()
  vi.unstubAllGlobals()
  modules.set([])
  me.set(null)
})

test('the computer decides between the light and the dark theme, and the next visit begins with it', () => {
  choose({ light: 'sunset', dark: 'forest' })
  stop = startTheme()
  expect(page.dataset.theme).toBe('sunset')
  nightfall(true)
  expect(page.dataset.theme).toBe('forest')
  expect(recall('theme')).toEqual({ light: 'sunset', dark: 'forest' })
})

test('one theme for day and night stays when it gets dark', () => {
  choose({ follows: false, light: 'forest' })
  stop = startTheme()
  nightfall(true)
  nightfall(false)
  expect(page.dataset.theme).toBe('forest')
  expect(recall('theme')).toEqual({ light: 'forest', dark: 'forest' })
})

test('a theme with values of its own stands on one of Podium, and takes them along when it goes', () => {
  expect(inCss(plum)).toBe('podium-dark')
  add('own', plum)
  choose({ follows: false, light: 'plum' })
  stop = startTheme()
  expect([page.dataset.theme, page.style.getPropertyValue('--bg'), shownTheme.get()]).toEqual(['podium-dark', '#1c1420', 'plum'])
  choose({ follows: false, light: 'sunset' })
  expect([page.dataset.theme, page.style.getPropertyValue('--bg')]).toEqual(['sunset', ''])
})

test('until a theme from the folder is there, the page keeps the one it stands on', () => {
  page.dataset.theme = 'podium-dark' // what theme.js made of the last visit
  choose({ follows: false, light: 'plum' })
  stop = startTheme()
  expect(page.dataset.theme).toBe('podium-dark')
  add('own', plum)
  expect(shownTheme.get()).toBe('plum')
  expect(recall('theme')).toEqual({ light: 'podium-dark', dark: 'podium-dark' })
})

test('a theme that is gone is replaced by one as light or dark as it has to be', () => {
  system.matches = true
  choose({ light: 'podium', dark: 'gone' })
  stop = startTheme()
  expect(page.dataset.theme).toBe('podium-dark')
})

test('the next visit begins with what is shown now, also when the chosen theme is not there', () => {
  page.dataset.theme = 'podium-dark'
  choose({ follows: false, light: 'plum' })
  stop = startTheme()
  expect(recall('theme')).toEqual({ light: 'podium-dark', dark: 'podium-dark' })
})

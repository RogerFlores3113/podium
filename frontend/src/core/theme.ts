// Which colours the window has. public/theme.js does the same for the moment before this is loaded.
import type { Theme } from './module'
import { slot } from './registry'
import { me } from './me'
import { ui, useUi } from './settings'
import { createStore, remember } from './store'

/** With `follows` the computer decides between the two. Otherwise `light` is used all the time, whatever it is. */
export interface ThemeChoice {
  follows: boolean
  light: string
  dark: string
}

export const USUAL: ThemeChoice = { follows: true, light: 'podium', dark: 'podium-dark' }

const darkness = () => matchMedia('(prefers-color-scheme: dark)')

export function useThemeChoice(): [ThemeChoice, (choice: ThemeChoice) => void] {
  return useUi('theme', USUAL)
}

export function themeOf(choice: ThemeChoice, isDark: boolean, themes: Theme[]): Theme | undefined {
  const id = choice.follows && isDark ? choice.dark : choice.light
  return themes.find(theme => theme.id === id) ?? themes.find(theme => theme.dark === (choice.follows && isDark))
}

/** Puts the chosen colours on the page, now and whenever the choice or the computer changes. */
export function startTheme(): () => void {
  const apply = () => {
    const choice = me.get() ? { ...USUAL, ...ui<Partial<ThemeChoice>>('theme', {}) } : null
    if (!choice) return
    const { light, dark, follows } = choice
    remember('theme', { light, dark: follows ? dark : light })
    const theme = themeOf(choice, darkness().matches, slot('theme'))
    if (theme) show(theme)
  }
  apply()
  const system = darkness()
  system.addEventListener('change', apply)
  const stop = me.subscribe(apply)
  return () => {
    system.removeEventListener('change', apply)
    stop()
  }
}

/** For what is drawn in the colours of the page, and has to be drawn again in others. */
export const shownTheme = createStore(USUAL.light)

let given: string[] = []

export function show(theme: Theme): void {
  const page = document.documentElement
  page.dataset.theme = theme.id
  for (const name of given) page.style.removeProperty(name)
  given = Object.keys(theme.tokens ?? {})
  for (const [name, value] of Object.entries(theme.tokens ?? {})) page.style.setProperty(name, value)
  if (theme.tokens) page.style.colorScheme = theme.dark ? 'dark' : 'light'
  else page.style.removeProperty('color-scheme')
  // The frame of an installed window has the colour of the sidebar.
  const side = getComputedStyle(page).getPropertyValue('--side').trim()
  document.querySelector('meta[name=theme-color]')?.setAttribute('content', side)
  shownTheme.set(theme.id)
}


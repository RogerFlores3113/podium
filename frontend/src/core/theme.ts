// Which colours the window has. public/theme.js does the same for the moment before this is loaded.
import type { Theme } from './module'
import { onFills, slot } from './registry'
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

function themeOf(choice: ThemeChoice, isDark: boolean): Theme | undefined {
  const id = choice.follows && isDark ? choice.dark : choice.light
  return slot('theme').find(theme => theme.id === id)
}

/** For one that is missing: what the page shows already, if that is as light or dark as it has to be. */
function another(choice: ThemeChoice, isDark: boolean): Theme | undefined {
  const fitting = slot('theme').filter(theme => !choice.follows || theme.dark === isDark)
  return fitting.find(theme => theme.id === document.documentElement.dataset.theme) ?? fitting[0]
}

/** The colours in CSS. A theme with values of its own names only some, and the rest comes from one of Podium's. */
export const inCss = (theme: Theme): string => (theme.tokens ? (theme.dark ? USUAL.dark : USUAL.light) : theme.id)

/** Puts the chosen colours on the page, now and whenever the choice, the computer or the themes change. */
export function startTheme(): () => void {
  const apply = () => {
    if (!me.get()) return
    const choice = { ...USUAL, ...ui<Partial<ThemeChoice>>('theme', {}) }
    const [light, dark] = [themeOf(choice, false), themeOf(choice, true)]
    remember('theme', { light: light && inCss(light), dark: dark && inCss(dark) })
    const { matches: isDark } = darkness()
    // One from the person's folder comes a moment later, or not at all.
    const theme = (isDark ? dark : light) ?? another(choice, isDark)
    if (theme) show(theme)
  }
  apply()
  const system = darkness()
  system.addEventListener('change', apply)
  const stops = [me.subscribe(apply), onFills(apply)]
  return () => {
    system.removeEventListener('change', apply)
    stops.forEach(stop => stop())
  }
}

/** For what is drawn in the colours of the page, and has to be drawn again in others. */
export const shownTheme = createStore(USUAL.light)

let given: string[] = []

export function show(theme: Theme): void {
  const page = document.documentElement
  page.dataset.theme = inCss(theme)
  for (const name of given) page.style.removeProperty(name)
  given = Object.keys(theme.tokens ?? {})
  for (const [name, value] of Object.entries(theme.tokens ?? {})) page.style.setProperty(name, value)
  // The frame of an installed window has the colour of the sidebar.
  const side = getComputedStyle(page).getPropertyValue('--side').trim()
  document.querySelector('meta[name=theme-color]')?.setAttribute('content', side)
  shownTheme.set(theme.id)
}


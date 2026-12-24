import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { me } from '../../core/me'
import { ui } from '../../core/settings'

/** What messages are written in, and how wide they get. The usual values are in ui/tokens.css. */
export const SIZES = { small: '14px', normal: '', large: '17px', larger: '19px' }
export const WIDTHS = { normal: '', wide: '64rem' }

function startSizes(): () => void {
  const apply = () => {
    const { style } = document.documentElement
    style.setProperty('--fs-chat', SIZES[ui<keyof typeof SIZES>('text_size', 'normal')] ?? '')
    style.setProperty('--column', WIDTHS[ui<keyof typeof WIDTHS>('width', 'normal')] ?? '')
  }
  apply()
  return me.subscribe(apply)
}

export const appearanceModule: Module = {
  id: 'appearance',
  name: 'Appearance',
  about: 'Themes, and the size of text.',
  fixed: true,
  start: startSizes,
  fills: {
    settingsPage: [
      {
        id: 'appearance',
        name: 'Appearance',
        order: 20,
        words: 'theme dark light colours text size width',
        view: lazily(() => import('./page').then(module => module.AppearancePage)),
      },
    ],
  },
}

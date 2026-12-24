import { lazily } from '../../core/lazily'
import { me } from '../../core/me'
import type { Module } from '../../core/module'
import { ui } from '../../core/settings'

const NONE: string[] = []

/** The page that switches the others on and off, and those from the person's own folder. */
export const modulesModule: Module = {
  id: 'modules',
  name: 'Modules',
  about: 'Switches parts of Podium on and off.',
  fixed: true,
  fills: {
    settingsPage: [
      {
        id: 'modules',
        name: 'Modules',
        order: 70,
        words: 'features plugins extensions switch off',
        view: lazily(() => import('./page').then(module => module.ModulesPage)),
      },
    ],
  },
  start: followOwn,
}

/** Most people have none in their folder. What loads them comes with the first one. */
function followOwn(): () => void {
  let known = NONE
  const look = () => {
    const wanted = ui('own', NONE)
    if (wanted === known) return
    known = wanted
    void import('./own').then(own => own.keepUp())
  }
  look()
  return me.subscribe(look)
}

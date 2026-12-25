import type { Module } from '../../core/module'
import { signOut } from '../../core/session'
import { AccountSettings, GuestNote } from './parts'

export const accountModule: Module = {
  id: 'account',
  name: 'Signing in',
  about: 'Signs you out of this browser.',
  fixed: true,
  fills: {
    sidebarPart: [{ id: 'guest', order: 5, view: GuestNote }],
    settingsPart: [{ id: 'account', page: 'general', order: 90, view: AccountSettings }],
    command: [{ id: 'signOut', name: 'Sign out', run: signOut }],
  },
}

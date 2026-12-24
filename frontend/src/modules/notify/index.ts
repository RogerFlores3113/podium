import type { Module } from '../../core/module'
import { NotifySettings } from './settings'
import { startTelling } from './tell'

export const notifyModule: Module = {
  id: 'notify',
  name: 'Notifications',
  about: 'Tells you when a reply is done or a tool asks to run while you are elsewhere.',
  works: () => 'Notification' in globalThis,
  start: startTelling,
  fills: { settingsPart: [{ id: 'notify', page: 'general', order: 40, view: NotifySettings }] },
}

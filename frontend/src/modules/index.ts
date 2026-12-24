import type { Module } from '../core/module'
import { chatsModule } from './chats'
import { modelsModule } from './models'
import { settingsModule } from './settings'
import { windowModule } from './window'

/** Everything that ships with Podium. The order is the order in Settings. */
export const builtIn: Module[] = [chatsModule, modelsModule, windowModule, settingsModule]

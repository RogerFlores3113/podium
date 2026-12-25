import type { Module } from '../core/module'
import { accountModule } from './account'
import { appearanceModule } from './appearance'
import { chatsModule } from './chats'
import { compareModule } from './compare'
import { dataModule } from './data'
import { diagramsModule } from './diagrams'
import { dictationModule } from './dictation'
import { filesModule } from './files'
import { memoryModule } from './memory'
import { modelsModule } from './models'
import { modulesModule } from './modules'
import { notifyModule } from './notify'
import { personalModule } from './personal'
import { picturesModule } from './pictures'
import { previewModule } from './preview'
import { projectsModule } from './projects'
import { promptsModule } from './prompts'
import { pythonModule } from './python'
import { quoteModule } from './quote'
import { searchModule } from './search'
import { settingsModule } from './settings'
import { shareModule } from './share'
import { shortcutsModule } from './shortcuts'
import { skillsModule } from './skills'
import { toolsModule } from './tools'
import { usageModule } from './usage'
import { voiceModule } from './voice'
import { webModule } from './web'
import { windowModule } from './window'

/** Everything that ships with Podium. The order is the order in Settings. */
export const builtIn: Module[] = [
  chatsModule,
  modelsModule,
  windowModule,
  settingsModule,
  personalModule,
  appearanceModule,
  toolsModule,
  shareModule,
  modulesModule,
  searchModule,
  webModule,
  projectsModule,
  filesModule,
  memoryModule,
  promptsModule,
  skillsModule,
  previewModule,
  quoteModule,
  compareModule,
  diagramsModule,
  dictationModule,
  voiceModule,
  notifyModule,
  picturesModule,
  pythonModule,
  shortcutsModule,
  usageModule,
  dataModule,
  accountModule,
]

import '@fontsource-variable/inter'
import '@fontsource-variable/jetbrains-mono'
import './ui/tokens.css'
import './ui/themes.css'
import './ui/base.css'
import './ui/ui.css'
import './shell/shell.css'
import './markdown/markdown.css'
import './chat/chat.css'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { begin } from './core/session'
import { register } from './core/registry'
import { builtIn } from './modules'
import { App } from './shell/app'

register(...builtIn)
void begin()
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

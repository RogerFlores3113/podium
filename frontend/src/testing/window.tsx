import { act, render, waitFor } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, expect } from 'vitest'
import { forgetEverything } from '../api/data'
import type { Connection, Me, ModelInfo } from '../api/types'
import { current } from '../chat/open'
import { leaving } from '../core/leaving'
import { modules, register } from '../core/registry'
import { navigate } from '../core/router'
import { session } from '../core/session'
import { me } from '../core/me'
import { settings } from '../core/settings'
import { forgetAll } from '../core/store'
import { toasts } from '../core/toasts'
import { builtIn } from '../modules'
import { App } from '../shell/app'
import { MODEL } from './chats'
import { signInAs, someone } from './people'
import { settled, withServer, type FakeServer } from './server'

export function model(id: string, more: Partial<ModelInfo> = {}): ModelInfo {
  return { id, name: '', kind: 'chat', source: 'provider', ...more } as ModelInfo
}

export function connection(more: Partial<Connection> = {}): Connection {
  return {
    id: MODEL.connection_id,
    name: 'Test',
    preset: 'openai',
    protocol: 'openai-chat',
    base_url: 'https://api.example.com/v1',
    local: false,
    has_key: true,
    key_hint: '…1234',
    key_env: null,
    header_names: [],
    options: {},
    models: [model(MODEL.model_id, { name: 'Fast 1' })],
    models_at: '2026-12-24T10:00:00Z',
    enabled: true,
    last_error: null,
    ...more,
  }
}

const EMPTY = ['GET /projects', 'GET /files', 'GET /presets', 'GET /runs', 'GET /prompts', 'GET /skills', 'GET /memories'] as const

/** The whole window with everything that ships. The server has one model and nothing else until a test says more. */
export function withWindow(): { readonly server: FakeServer; visit(path: string, person?: Me): Promise<UserEvent> } {
  const held = withServer()
  beforeEach(() => {
    register(...builtIn)
    for (const route of EMPTY) held.server.on(route, [])
    held.server
      .on('GET /chats', { pinned: [], chats: [], more: false })
      .on('GET /connections', [connection()])
      .on('GET /connections/detect', [])
      .on('GET /modules', { folder: '/home/me/podium/modules', modules: [] })
      .on('GET /me', () => me.get())
      .on('PATCH /settings', ({ body }) => ({ ...settings(), ...body, ui: { ...settings()!.ui, ...body.ui } }))
  })
  afterEach(() => {
    session.set({ phase: 'starting' })
    me.set(null)
    current.set(null)
    toasts.set([])
    leaving.set(new Set())
    modules.set([])
    forgetEverything()
    forgetAll()
  })
  return {
    get server() {
      return held.server
    },
    async visit(path, person = someone()) {
      const user = userEvent.setup()
      signInAs(person)
      session.set({ phase: 'in' })
      navigate(path)
      render(<App />)
      await act(settled)
      // Most pages are loaded when they are first shown, and settings show their index before that.
      await waitFor(() => expect(document.querySelector('main > :not(.settings), .settings-body > nav + *')).toBeTruthy())
      return user
    },
  }
}

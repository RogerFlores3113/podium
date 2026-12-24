import type { Me, UserSettings } from '../api/types'
import { me } from '../core/me'

const SETTINGS: UserSettings = {
  about: '',
  instructions: '',
  default_model: null,
  helper_model: null,
  embedding_model: null,
  image_model: null,
  transcription_model: null,
  name_chats: 'model',
  memory: true,
  memory_from_chats: false,
  past_chats: true,
  search_engine: 'auto',
  tool_rules: {},
  share: { on: false, tools: null },
  ui: {},
}

/** Someone who is signed in to a local Podium, for tests. */
export function someone(settings: Partial<UserSettings> = {}, more: Partial<Me> = {}): Me {
  return {
    user_id: 'local',
    guest: false,
    settings: { ...SETTINGS, ...settings },
    files_key: 'key',
    abilities: { connections: true, mcp_programs: true, modules: true },
    ...more,
  }
}

export function signInAs(person: Me = someone()): void {
  me.set(person)
}

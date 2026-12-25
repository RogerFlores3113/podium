import type { Chat, Message, ModelRef } from '../api/types'

export const MODEL: ModelRef = { connection_id: 'conn', model_id: 'fast-1' }

/** Ids that begin with q are questions, all others are replies. */
export function message(id: string, parent: string | null, more: Partial<Message> = {}): Message {
  const isQuestion = id.startsWith('q')
  return {
    id,
    parent_id: parent,
    role: isQuestion ? 'user' : 'assistant',
    status: 'complete',
    parts: [{ type: 'text', text: `Text of ${id}`, step: 0 }],
    model: isQuestion ? null : { connection_id: MODEL.connection_id, connection: 'Test', id: MODEL.model_id, name: 'Fast 1', effort: null },
    usage: null,
    error: null,
    created_at: '2026-12-24T10:00:00Z',
    finished_at: '2026-12-24T10:00:05Z',
    ...more,
  }
}

export function chat(id: string, more: Partial<Chat> = {}): Chat {
  return {
    id,
    title: `Chat ${id}`,
    project_id: null,
    settings: {},
    leaf_id: null,
    temporary: false,
    pinned_at: null,
    archived_at: null,
    created_at: '2026-12-24T10:00:00Z',
    updated_at: '2026-12-24T10:00:00Z',
    ...more,
  }
}

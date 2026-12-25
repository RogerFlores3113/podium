// A chat that is dragged with the mouse, on its way to somewhere that takes chats.
import type { Chat } from '../api/types'

export const CHAT = 'application/x-podium-chat'

export function pickUp({ id, project_id }: Chat, data: DataTransfer): void {
  data.setData(CHAT, JSON.stringify({ id, project_id }))
}

export const chatIn = (data: DataTransfer): Pick<Chat, 'id' | 'project_id'> => JSON.parse(data.getData(CHAT))

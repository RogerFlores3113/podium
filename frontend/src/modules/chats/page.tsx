import { chatOf, freshChat } from '../../chat/open'
import { ChatView } from '../../chat/view/chat-view'

/** Both addresses show the same thing, so a new chat gets its address without being drawn again. */
export function ChatPage({ params }: { params: Record<string, string> }) {
  const chat = params.id ? chatOf(params.id) : freshChat()
  return <ChatView key={chat.id} chat={chat} />
}

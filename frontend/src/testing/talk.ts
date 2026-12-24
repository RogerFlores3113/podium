import { act } from '@testing-library/react'
import type { Frame } from '../chat/frames'
import type { NewReply } from '../api/schema'
import type { Message, Part } from '../api/types'
import { message, MODEL } from './chats'
import { settled, Stream, type FakeServer } from './server'

/** Plays the model: answers the messages that a test sends in the window, one piece at a time. */
export class Talk {
  readonly #server: FakeServer
  #stream = new Stream()

  constructor(server: FakeServer) {
    this.#server = server
    server.on('POST /runs', () => (this.#stream = new Stream()))
  }

  /** What the window sent last. */
  get asked() {
    return this.#server.to('POST /runs').at(-1)!.body
  }

  get reply(): string {
    return this.asked.replies[0].id
  }

  /** The reply has these parts now, and is still being written. */
  async says(...parts: Part[]): Promise<void> {
    const { message: question, parent_id, chat_id, replies } = this.asked
    await this.send({
      type: 'snapshot',
      run_id: 'run',
      chat_id,
      title: 'A chat',
      messages: [
        ...(question ? [message(question.id, parent_id, { role: 'user', model: null, parts: question.parts })] : []),
        ...replies.map((reply: NewReply) => message(reply.id, question?.id ?? parent_id, { role: 'assistant', status: 'running', parts, model: by(reply) })),
      ],
    })
  }

  /** The last word of the reply. */
  async ends(parts: Part[], more: Partial<Message> = {}): Promise<void> {
    const { message: question, parent_id, replies } = this.asked
    for (const reply of replies as NewReply[]) {
      await this.send({ type: 'message', message: message(reply.id, question?.id ?? parent_id, { role: 'assistant', parts, model: by(reply), ...more }) })
    }
    await this.send({ type: 'end' })
  }

  async send(...frames: Frame[]): Promise<void> {
    await act(async () => {
      await settled()
      await this.#stream.send(...frames)
    })
  }
}

export const words = (text: string): Part => ({ type: 'text', text, step: 0 })

/** The one model that every test has, or another one that was asked. */
function by({ model: { connection_id, model_id }, effort = null }: NewReply): Message['model'] {
  const usual = message('r', null).model!
  return { ...usual, connection_id, effort, ...(model_id !== MODEL.model_id && { id: model_id, name: model_id }) }
}

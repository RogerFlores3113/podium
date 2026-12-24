import { act } from '@testing-library/react'
import type { Frame } from '../chat/frames'
import type { Message, Part } from '../api/types'
import { message } from './chats'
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
        ...replies.map(({ id }: { id: string }) => message(id, question?.id ?? parent_id, { role: 'assistant', status: 'running', parts })),
      ],
    })
  }

  /** The last word of the reply. */
  async ends(parts: Part[], more: Partial<Message> = {}): Promise<void> {
    const { message: question, parent_id, replies } = this.asked
    for (const { id } of replies) await this.send({ type: 'message', message: message(id, question?.id ?? parent_id, { role: 'assistant', parts, ...more }) })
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

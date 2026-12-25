// The models that can be talked to, and which of them a chat begins with.
import { useMemo } from 'react'
import { knownData, useData } from '../api/data'
import type { Connection, Message, ModelInfo, ModelRef } from '../api/types'
import type { Choice } from '../core/module'
import { settings } from '../core/settings'
import { createKept } from '../core/store'

/** A model together with the connection it is reached through. */
export interface Offer {
  key: string
  ref: ModelRef
  info: ModelInfo
  connection: Connection
}

export const keyOf = ({ connection_id, model_id }: ModelRef): string => `${connection_id}/${model_id}`

/** Some models for chats write down recordings, too. */
const isFor = (info: ModelInfo, kind: ModelInfo['kind']): boolean => info.kind === kind || (kind === 'transcription' && info.transcribes === true)

export function offersOf(connections: Connection[], kind: ModelInfo['kind'] = 'chat'): Offer[] {
  return connections
    .filter(connection => connection.enabled)
    .flatMap(connection =>
      connection.models
        .filter(info => isFor(info, kind))
        .map(info => {
          const ref = { connection_id: connection.id, model_id: info.id }
          return { key: keyOf(ref), ref, info, connection }
        }),
    )
}

export function useOffers(): { offers: Offer[]; loading: boolean } {
  const { data, loading } = useData('GET /connections')
  return { offers: useMemo(() => offersOf(data ?? []), [data]), loading: loading && !data }
}

/** What is known without waiting. */
export const knownOffers = (): Offer[] => offersOf(knownData('GET /connections') ?? [])

export const nameOf = ({ id, name }: Pick<ModelInfo, 'id' | 'name'>): string => name || id

/** The model used last in this browser. New chats begin with it when no default is set. */
export const lastChoice = createKept<Choice | null>('model', null)

/** The first of these that is still there: what the chat used, the default, what was used last, any model at all. */
export function firstChoice(offers: Offer[], ofChat: Record<string, unknown> = {}): Choice | null {
  const chosen = ofChat.model as ModelRef | undefined
  const last = lastChoice.get()
  const wanted: Choice[] = []
  if (chosen) wanted.push({ model: chosen, effort: (ofChat.effort as string | null | undefined) ?? null })
  const fallback = settings()?.default_model
  if (fallback) wanted.push({ model: fallback, effort: last && keyOf(last.model) === keyOf(fallback) ? last.effort : null })
  if (last) wanted.push(last)
  const known = new Set(offers.map(offer => offer.key))
  const first = offers[0]
  return wanted.find(choice => known.has(keyOf(choice.model))) ?? (first ? { model: first.ref, effort: null } : null)
}

/** The model that wrote this reply, when it can still be used. */
export function choiceOf(message: Message, offers: Offer[]): Choice | null {
  const { model } = message
  if (!model?.connection_id) return null
  const ref = { connection_id: model.connection_id, model_id: model.id }
  return offers.some(offer => offer.key === keyOf(ref)) ? { model: ref, effort: model.effort } : null
}

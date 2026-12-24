import type { Message } from '../../api/types'
import { dollars, duration, short } from '../../core/format'

/** Which model wrote it, how much, how fast. Everything else is in the tip. */
export function ReplyNote({ message: { model, usage, finished_at } }: { message: Message }) {
  if (!model) return null
  const words = [model.name || model.id, usage?.output && `${usage.output.toLocaleString()} tokens`, usage?.tps && `${Math.round(usage.tps)}/s`]
  const more = [
    model.connection,
    model.effort && `effort ${model.effort}`,
    usage?.input && `${short(usage.input)} tokens read`,
    usage?.cached && `${short(usage.cached)} of them cached`,
    usage?.ttft_ms && `first word after ${usage.ttft_ms < 1000 ? `${usage.ttft_ms} ms` : duration(usage.ttft_ms)}`,
    usage?.cost != null && `about ${dollars(usage.cost)}`,
    finished_at && new Date(finished_at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }),
  ]
  return (
    <span className="message-note" data-tip={more.filter(Boolean).join(' · ')}>
      {words.filter(Boolean).join(' · ')}
    </span>
  )
}

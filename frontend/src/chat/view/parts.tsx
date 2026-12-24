import type { Message, Part } from '../../api/types'
import { bytes, many } from '../../core/format'
import type { Picture, Slots } from '../../core/module'
import { useSlot } from '../../core/registry'
import { Markdown } from '../../markdown/render'
import { TickButton } from '../../ui/copy'
import { Guard } from '../../ui/guard'
import { Icon } from '../../ui/icon'
import { Toolbar } from '../../ui/toolbar'
import { fileAddress, openFile } from '../files'
import { Fold } from './fold'

/** Any piece of a message that is not a step on the way. */
export function PartView({ part, message, isLive }: { part: Part; message: Message; isLive: boolean }) {
  const fill = useSlot('part').find(item => item.type === part.type)
  const plain = part.type === 'text' ? <Written text={part.text} isLive={isLive} /> : null
  if (!fill) return plain
  return (
    <Guard fallback={plain}>
      <fill.view part={part} message={message} />
    </Guard>
  )
}

/** A model can write anything. What cannot be drawn is still there to be read. */
function Written({ text, isLive }: { text: string; isLive: boolean }) {
  return (
    <Guard fallback={<p className="bubble-text">{text}</p>} retry={text}>
      <Markdown text={text} live={isLive} />
    </Guard>
  )
}

/** A picture that was sent or made, and a card for every other file. */
export function FileView({ id, name, kind, size }: { id: string; name: string; kind: string; size?: number }) {
  const open = () => openFile(id)
  if (kind === 'image') {
    return (
      <div className="picture">
        <button type="button" onClick={open}>
          <img src={fileAddress(id)} alt={name || 'Picture'} loading="lazy" />
        </button>
        <PictureActions id={id} name={name} />
      </div>
    )
  }
  return (
    <button type="button" className="chip" onClick={open}>
      <span className="cut">{name}</span>
      {size !== undefined && <span className="muted">{bytes(size)}</span>}
    </button>
  )
}

/** What modules can do with a picture. */
export function PictureActions(picture: Picture) {
  const fills = useSlot('pictureAction').filter(item => item.when?.() ?? true)
  if (!fills.length) return null
  return (
    <Toolbar label="Picture" className="picture-actions">
      {fills.map(({ id, name, icon, run }) => (
        <TickButton key={id} small icon={icon} label={name} run={() => run(picture)} />
      ))}
    </Toolbar>
  )
}

function Sources({ part }: { part: Part }) {
  if (part.type !== 'sources' || !part.items.length) return null
  return (
    <Fold title={many(part.items.length, 'source')}>
      <Links items={part.items} />
    </Fold>
  )
}

export function Links({ items }: { items: { url: string; title: string }[] }) {
  return (
    <ol className="links">
      {items.map(({ url, title }, index) => (
        <li key={index}>
          <a href={/^https?:/i.test(url) ? url : undefined} target="_blank" rel="noreferrer" data-tip={url.slice(0, 160)}>
            {title || url}
          </a>{' '}
          <span className="muted">{hostOf(url)}</span>
        </li>
      ))}
    </ol>
  )
}

export function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return ''
  }
}

/** How the pieces are drawn that every chat can have. */
export const parts: Slots['part'][] = [
  { type: 'file', view: ({ part }) => part.type === 'file' && <FileView id={part.file_id} name={part.name} kind={part.kind} size={part.size} /> },
  { type: 'quote', view: ({ part }) => part.type === 'quote' && <blockquote className="quoted">{part.text}</blockquote> },
  { type: 'skill', view: ({ part }) => part.type === 'skill' && <span className="chip">/{part.name}</span> },
  { type: 'sources', view: Sources },
  {
    type: 'notice',
    view: ({ part }) =>
      part.type === 'notice' && (
        <p className="notice">
          <Icon name="end" size={14} />
          {part.text}
        </p>
      ),
  },
]

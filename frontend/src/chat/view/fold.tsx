import { useState, type ReactNode } from 'react'
import { Icon } from '../../ui/icon'

/** One quiet line. What is behind it is only made when someone opens it. */
export function Fold({ title, note, end, children }: { title: string; note?: string; end?: ReactNode; children?: ReactNode }) {
  const [isOpen, setOpen] = useState(false)
  const words = (
    <>
      <span className="fold-title">{title}</span>
      {note && <span className="fold-note cut">{note}</span>}
      {end}
    </>
  )
  if (!children) return <div className="fold">{words}</div>
  return (
    <>
      <button type="button" className="fold" aria-expanded={isOpen} onClick={() => setOpen(!isOpen)}>
        {words}
        <Icon name="right" size={14} />
      </button>
      {isOpen && <div className="fold-body">{children}</div>}
    </>
  )
}

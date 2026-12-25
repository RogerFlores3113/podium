import type { ReactNode } from 'react'
import type { ApiError } from '../api/client'
import { Button } from './button'

/** A page beside the sidebar: a title, at most one primary button, then the content. */
export function Page({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <div className="page">
      <div className="page-column">
        <header className="page-head">
          <h1>{title}</h1>
          {action}
        </header>
        {children}
      </div>
    </div>
  )
}

export function Section({ title, note, action, children }: { title?: string; note?: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="section">
      {title && (
        <div className="section-head">
          <h2 className="section-title">{title}</h2>
          {action}
        </div>
      )}
      {note && <p className="section-note">{note}</p>}
      {children}
    </section>
  )
}

export function Rows({ children, label }: { children: ReactNode; label?: string }) {
  return (
    <div className="rows" role={label ? 'list' : undefined} aria-label={label}>
      {children}
    </div>
  )
}

/** One line of a list or of the settings: what it is on the left, what can be done on the right. */
export function Row({ start, title, note, children, item }: { start?: ReactNode; title: ReactNode; note?: ReactNode; children?: ReactNode; item?: boolean }) {
  return (
    <div className="row" role={item ? 'listitem' : undefined}>
      {start}
      <div className="row-words">
        <div className="row-title">{title}</div>
        {note && <div className="row-note">{note}</div>}
      </div>
      {children && <div className="row-end">{children}</div>}
    </div>
  )
}

/** Nothing here yet: one line, and the one thing to do about it. */
export function Nothing({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="nothing">
      <span>{children}</span>
      {action}
    </div>
  )
}

/** What went wrong, in the server's own sentence, with a way to try again. */
export function Problem({ error, again, children }: { error: ApiError | string; again?: () => void; children?: ReactNode }) {
  const [text, detail] = typeof error === 'string' ? [error, ''] : [error.message, error.detail]
  return (
    <div className="problem" role="alert">
      <span title={detail || undefined}>{text}</span>
      {again && (
        <Button small onClick={again}>
          Try again
        </Button>
      )}
      {children}
    </div>
  )
}

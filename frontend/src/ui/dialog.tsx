import { useId, useLayoutEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react'
import { createOwn } from '../core/me'
import { useStore } from '../core/store'
import { Button } from './button'
import { TextField } from './fields'

interface DialogProps {
  title: string
  onClose(): void
  children?: ReactNode
  /** The buttons at the end, the most likely one last. */
  actions?: ReactNode
  wide?: boolean
  /** Only the frame. The title is read aloud and not shown. */
  bare?: boolean
  className?: string
}

/** A question that has to be dealt with first. The browser keeps the focus inside and gives it back afterwards. */
export function Dialog({ title, onClose, children, actions, wide, bare, className = '' }: DialogProps) {
  const box = useRef<HTMLDialogElement>(null)
  const isWritten = useRef(false)
  const name = useId()
  useLayoutEffect(() => {
    const element = box.current!
    const before = document.activeElement
    element.showModal()
    return () => {
      element.close()
      if (before === document.activeElement) focusAgain(before)
    }
  }, [])
  const pressed = (event: MouseEvent) => {
    // What somebody wrote is not thrown away by a click that went wrong.
    if (event.target === box.current && isBeside(box.current, event) && !isWritten.current) onClose()
  }
  return (
    // A click beside the box closes it. The keyboard has Esc.
    // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
    <dialog
      ref={box}
      className={`dialog ${wide ? 'wide' : ''} ${className}`}
      aria-labelledby={bare ? undefined : name}
      aria-label={bare ? title : undefined}
      onCancel={event => {
        event.preventDefault()
        onClose()
      }}
      onInput={() => (isWritten.current = !bare)}
      onMouseDown={pressed}
    >
      {bare ? (
        children
      ) : (
        <div className="dialog-box">
          <h2 className="dialog-title" id={name}>
            {title}
          </h2>
          {children}
          {actions && <div className="dialog-actions">{actions}</div>}
        </div>
      )}
    </dialog>
  )
}

/** Chrome gives the focus back, but what is typed goes nowhere until the field has got it once more. */
function focusAgain(element: Element | null): void {
  if (!(element instanceof HTMLElement)) return
  element.blur()
  element.focus({ preventScroll: true })
}

/** The dark around a dialog counts as the dialog itself, and so does its scrollbar. */
function isBeside(box: HTMLElement, { clientX: x, clientY: y }: MouseEvent): boolean {
  const { left, right, top, bottom } = box.getBoundingClientRect()
  return x < left || x > right || y < top || y > bottom
}

// ---- questions that are asked from code ----

interface Question {
  title: string
  text?: string
  /** What the button says, for example "Delete". */
  action: string
  danger?: boolean
  /** With a field, the answer is what was typed. */
  field?: { label: string; value: string }
  answer(value: string | null): void
}

const questions = createOwn<Question[]>([])

/** True when the person agreed. */
export async function confirm(question: { title: string; text?: string; action: string; danger?: boolean }): Promise<boolean> {
  return (await ask(question)) !== null
}

/** What was typed, or null when it was not answered. */
export function askFor(question: { title: string; text?: string; action: string; label: string; value?: string }): Promise<string | null> {
  const { label, value = '', ...rest } = question
  return ask({ ...rest, field: { label, value } })
}

function ask(question: Omit<Question, 'answer'>): Promise<string | null> {
  return new Promise(resolve => {
    const entry: Question = {
      ...question,
      answer(value) {
        questions.set(now => now.filter(item => item !== entry))
        resolve(value)
      },
    }
    questions.set(now => [...now, entry])
  })
}

/** Shows what `confirm` and `askFor` ask. Once, near the root. */
export function Questions() {
  const question = useStore(questions, now => now[0])
  return question ? <Ask key={question.title} question={question} /> : null
}

function Ask({ question }: { question: Question }) {
  const [value, setValue] = useState(question.field?.value ?? '')
  const ready = !question.field || value.trim() !== ''
  const action = useRef<HTMLButtonElement>(null)
  // The browser starts at the first button, which is Cancel. That is right where something would be lost.
  useLayoutEffect(() => {
    if (!question.field && !question.danger) action.current!.focus()
  }, [question])
  return (
    <Dialog title={question.title} onClose={() => question.answer(null)}>
      <form
        method="dialog"
        className="dialog-box flat"
        onSubmit={event => {
          event.preventDefault()
          if (ready) question.answer(value.trim())
        }}
      >
        {question.text && <p>{question.text}</p>}
        {question.field && <TextField label={question.field.label} value={value} onChange={setValue} autoFocus selected />}
        <div className="dialog-actions">
          <Button onClick={() => question.answer(null)}>Cancel</Button>
          <Button ref={action} kind={question.danger ? 'danger' : 'primary'} submit disabled={!ready}>
            {question.action}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

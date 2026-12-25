import { useEffect, useId, useRef, useState, type HTMLInputTypeAttribute, type ReactNode } from 'react'

interface TextFieldProps {
  label: string
  value: string
  onChange(value: string): void
  hint?: ReactNode
  problem?: string
  placeholder?: string
  type?: HTMLInputTypeAttribute
  lines?: number
  /** For addresses, keys and commands: no spelling help, a font that keeps letters apart. */
  code?: boolean
  autoFocus?: boolean
  /** Start with everything selected, for a name that will be replaced. */
  selected?: boolean
  hideLabel?: boolean
  disabled?: boolean
  onBlur?(): void
}

export function TextField({ label, value, onChange, hint, problem, lines, code, selected, hideLabel, ...rest }: TextFieldProps) {
  const id = useId()
  const box = useRef<HTMLInputElement & HTMLTextAreaElement>(null)
  useEffect(() => {
    if (selected) box.current?.select()
  }, [selected])
  const Tag = lines ? 'textarea' : 'input'
  return (
    <div className="field">
      <label htmlFor={id} className={hideLabel ? 'unseen' : 'field-name'}>
        {label}
      </label>
      <Tag
        ref={box}
        id={id}
        className={`input ${code ? 'code' : ''}`}
        value={value}
        rows={lines}
        onChange={event => onChange(event.target.value)}
        aria-invalid={problem ? true : undefined}
        aria-describedby={hint || problem ? `${id}-more` : undefined}
        {...(code ? { spellCheck: false, autoCapitalize: 'off', autoComplete: 'off', autoCorrect: 'off' } : {})}
        {...rest}
      />
      {(problem || hint) && (
        <div id={`${id}-more`} className={problem ? 'field-problem' : 'field-hint'}>
          {problem || hint}
        </div>
      )}
    </div>
  )
}

interface KeptFieldProps extends Omit<TextFieldProps, 'onChange' | 'onBlur' | 'problem'> {
  /** Called a moment after the last key, and when the field is left. False means that it did not work. */
  onSave(value: string): unknown
}

/** A field that saves itself and says so. */
export function KeptField({ value, onSave, hint, ...rest }: KeptFieldProps) {
  const [text, setText] = useState(value)
  const [seen, setSeen] = useState(value)
  const [note, setNote] = useState('')
  const [sent, setSent] = useState<string | null>(null)
  const [saving, setSaving] = useState(0)
  const timer = useRef(0)

  // Changed somewhere else, for example in another tab.
  if (value !== seen) {
    setSeen(value)
    setSent(null)
    // While it saves, a step back means that it did not work. What was written stays.
    if (text === seen && !saving) setText(value)
  }

  const save = async () => {
    clearTimeout(timer.current)
    if (text === value || text === sent) return
    setSent(text)
    setSaving(now => now + 1)
    const isSaved = (await onSave(text)) !== false
    setSaving(now => now - 1)
    if (isSaved) setNote('Saved.')
    else setSent(null)
  }
  const saveNow = useRef(save)
  useEffect(() => {
    saveNow.current = save
  })
  // The page or the window is left before the pause is over.
  useEffect(() => {
    const leave = () => void saveNow.current()
    window.addEventListener('pagehide', leave)
    return () => {
      window.removeEventListener('pagehide', leave)
      leave()
    }
  }, [])

  return (
    <TextField
      {...rest}
      value={text}
      hint={note || hint}
      onBlur={() => void save()}
      onChange={next => {
        setText(next)
        setNote('')
        clearTimeout(timer.current)
        timer.current = window.setTimeout(() => void saveNow.current(), 700)
      }}
    />
  )
}

export function Select<T extends string>({ label, value, options, onChange, disabled }: {
  label: string
  value: T
  options: readonly { value: T; name: string }[]
  onChange(value: T): void
  disabled?: boolean
}) {
  return (
    <select className="input" aria-label={label} value={value} disabled={disabled} onChange={event => onChange(event.target.value as T)}>
      {options.map(option => (
        <option key={option.value} value={option.value}>
          {option.name}
        </option>
      ))}
    </select>
  )
}

/** The same with its name above it, for forms. */
export function SelectField<T extends string>({ label, hint, ...rest }: {
  label: string
  hint?: ReactNode
  value: T
  options: readonly { value: T; name: string }[]
  onChange(value: T): void
}) {
  return (
    <div className="field">
      <span className="field-name" aria-hidden="true">
        {label}
      </span>
      <Select label={label} {...rest} />
      {hint && <div className="field-hint">{hint}</div>}
    </div>
  )
}

export function Switch({ label, on, onChange, disabled }: { label: string; on: boolean; onChange(on: boolean): void; disabled?: boolean }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} className="switch" disabled={disabled} onClick={() => onChange(!on)} />
}

/** A few choices that are all worth seeing. Arrow keys move between them. */
export function Segments<T extends string>({ label, value, options, onChange }: {
  label: string
  value: T
  options: readonly { value: T; name: string }[]
  onChange(value: T): void
}) {
  const name = useId()
  return (
    <div className="segments" role="radiogroup" aria-label={label}>
      {options.map(option => (
        <label key={option.value}>
          <input type="radio" name={name} checked={option.value === value} onChange={() => onChange(option.value)} />
          {option.name}
        </label>
      ))}
    </div>
  )
}

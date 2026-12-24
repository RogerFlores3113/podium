import type { ButtonHTMLAttributes, MouseEvent, ReactNode, Ref } from 'react'
import { keysFor, command as commandOf } from '../core/commands'
import { shown } from '../core/keys'
import { Icon, type IconName } from './icon'

type Native = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'type'>

interface ButtonProps extends Native {
  /** At most one primary button in a view: the thing most people came for. */
  kind?: 'plain' | 'primary' | 'quiet' | 'danger'
  small?: boolean
  submit?: boolean
  /** Something is on its way. The button keeps its size and cannot be pressed twice. */
  busy?: boolean
  ref?: Ref<HTMLButtonElement>
}

export function Button({ kind = 'plain', small, submit, busy, className = '', disabled, ...rest }: ButtonProps) {
  const classes = ['button', kind, small && 'small', className].filter(Boolean).join(' ')
  return <button type={submit ? 'submit' : 'button'} className={classes} disabled={disabled || busy} aria-busy={busy || undefined} {...rest} />
}

interface IconButtonProps extends Omit<Native, 'children' | 'onClick'> {
  icon: IconName
  /** What it does, in one or two words. Read aloud, and shown as a tip. */
  label: string
  small?: boolean
  /** Runs this command, and shows its keys in the tip. */
  command?: string
  onClick?(event: MouseEvent<HTMLButtonElement>): void
  children?: ReactNode
  ref?: Ref<HTMLButtonElement>
}

export function IconButton({ icon, label, small, command, onClick, className = '', children, ...rest }: IconButtonProps) {
  const known = command ? commandOf(command) : undefined
  const keys = known && keysFor(known)[0]
  return (
    <button
      type="button"
      className={['icon-button', small && 'small', className].filter(Boolean).join(' ')}
      aria-label={label}
      data-tip={label}
      data-keys={keys ? shown(keys) : undefined}
      onClick={onClick ?? (() => known?.run())}
      {...rest}
    >
      {children ?? <Icon name={icon} size={small ? 16 : 18} />}
    </button>
  )
}

/** The keys of a command, the way this computer writes them. */
export function Keys({ of }: { of: string }) {
  const known = commandOf(of)
  const keys = known && keysFor(known)[0]
  return keys ? <kbd>{shown(keys)}</kbd> : null
}

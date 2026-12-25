import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { IconButton } from './button'
import { Floating } from './floating'
import { Icon, type IconName } from './icon'
import type { Side } from './place'

export interface MenuEntry {
  name: string
  note?: string
  icon?: IconName
  /** Set for choices: true shows a tick, false leaves room for one. */
  checked?: boolean
  danger?: boolean
  disabled?: boolean
  run(): void
}
/** An entry, a line between groups, or the title of a group. */
export type MenuItem = MenuEntry | 'line' | { title: string }

const isEntry = (item: MenuItem): item is MenuEntry => typeof item === 'object' && 'run' in item

interface MenuProps extends Side {
  label: string
  items: MenuItem[]
  anchor: HTMLElement | DOMRect
  onClose(): void
}

export function Menu({ label, items, anchor, onClose, ...where }: MenuProps) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => box.current?.querySelector<HTMLElement>('[role^=menuitem]:not([aria-disabled])')?.focus(), [])

  const move = (event: KeyboardEvent) => {
    const entries = [...box.current!.querySelectorAll<HTMLElement>('[role^=menuitem]:not([aria-disabled])')]
    const at = entries.indexOf(document.activeElement as HTMLElement)
    const steps: Record<string, number> = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: -1 }
    if (event.key === 'Tab') {
      event.preventDefault()
      onClose()
    } else if (event.key in steps) {
      event.preventDefault()
      entries.at(steps[event.key]! % entries.length)?.focus()
    } else if (/^\S$/.test(event.key) && !event.metaKey && !event.ctrlKey) {
      const starts = (entry: HTMLElement) => entry.textContent!.toLowerCase().startsWith(event.key.toLowerCase())
      const next = [...entries.slice(at + 1), ...entries.slice(0, at + 1)].find(starts)
      next?.focus()
    }
  }

  return (
    <Floating box={box} anchor={anchor} onClose={onClose} role="menu" aria-label={label} className="menu" onKeyDown={move} {...where}>
      {items.map((item, index) =>
        isEntry(item) ? (
          <Entry key={index} item={item} onClose={onClose} />
        ) : item === 'line' ? (
          <hr key={index} className="menu-line" />
        ) : (
          <div key={index} className="menu-title" role="presentation">
            {item.title}
          </div>
        ),
      )}
    </Floating>
  )
}

function Entry({ item, onClose }: { item: MenuEntry; onClose(): void }) {
  const choice = item.checked !== undefined
  return (
    <button
      type="button"
      role={choice ? 'menuitemcheckbox' : 'menuitem'}
      aria-checked={item.checked}
      aria-disabled={item.disabled || undefined}
      tabIndex={-1}
      className={`menu-item ${item.danger ? 'danger' : ''}`}
      onPointerMove={event => !item.disabled && document.activeElement !== event.currentTarget && event.currentTarget.focus({ preventScroll: true })}
      onClick={() => {
        if (item.disabled) return
        onClose()
        item.run()
      }}
    >
      {item.icon && <Icon name={item.icon} size={16} />}
      <span className="grow">{item.name}</span>
      {item.note && <span className="note">{item.note}</span>}
      {choice && <span className="tick" style={{ visibility: item.checked ? 'visible' : 'hidden' }}><Icon name="check" size={16} /></span>}
    </button>
  )
}

interface MenuButtonProps extends Side {
  label: string
  /** Asked for when the menu opens, so it can depend on what is true then. It gets the button. */
  items: (button: HTMLElement) => MenuItem[]
  icon?: IconName
  small?: boolean
  className?: string
  /** Words instead of the icon. */
  children?: ReactNode
}

/** A button with a menu. */
export function MenuButton({ label, items, icon = 'more', small, className = '', children, ...where }: MenuButtonProps) {
  const [open, setOpen] = useState<{ anchor: HTMLElement; items: MenuItem[] } | null>(null)
  const toggle = (anchor: HTMLElement) => setOpen(open ? null : { anchor, items: items(anchor) })
  const state = { 'aria-haspopup': 'menu', 'aria-expanded': Boolean(open), className } as const
  return (
    <>
      {children ? (
        <button type="button" {...state} onClick={event => toggle(event.currentTarget)}>
          {children}
        </button>
      ) : (
        <IconButton icon={icon} label={label} small={small} {...state} onClick={event => toggle(event.currentTarget)} />
      )}
      {open && <Menu label={label} items={open.items} anchor={open.anchor} onClose={() => setOpen(null)} {...where} />}
    </>
  )
}

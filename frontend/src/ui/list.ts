import { useId, useState, type KeyboardEvent, type MouseEvent, type PointerEvent } from 'react'

/**
 * A list that is steered from a text field: arrows move, Enter chooses, the field keeps the focus.
 * Spread `input` on the field, `list` on the list and `option(item)` on each line.
 */
export function useList<T extends { id: string }>(items: readonly T[], choose: (item: T, event: KeyboardEvent | MouseEvent) => void) {
  const base = useId()
  const [chosen, setChosen] = useState<string | null>(null)
  const at = Math.max(0, items.findIndex(item => item.id === chosen))
  const active = items[at]
  const idOf = (item: T) => `${base}-${item.id}`

  const go = (index: number) => {
    const next = items[(index + items.length) % items.length]
    if (!next) return
    setChosen(next.id)
    // After the new line is marked.
    requestAnimationFrame(() => document.getElementById(idOf(next))?.scrollIntoView?.({ block: 'nearest' }))
  }

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing || !items.length) return
    const steps: Record<string, () => void> = {
      ArrowDown: () => go(at + 1),
      ArrowUp: () => go(at - 1),
      Enter: () => active && choose(active, event),
    }
    const step = steps[event.key]
    if (!step) return
    event.preventDefault()
    step()
  }

  return {
    active,
    activate: (item: T) => setChosen(item.id),
    onKeyDown,
    input: {
      role: 'combobox',
      'aria-expanded': true,
      'aria-controls': base,
      'aria-activedescendant': active ? idOf(active) : undefined,
      'aria-autocomplete': 'list',
      onKeyDown,
    } as const,
    list: { id: base, role: 'listbox' } as const,
    option: (item: T) =>
      ({
        id: idOf(item),
        role: 'option',
        'aria-selected': item === active,
        // Only a mouse that moves, not a list that scrolls under it.
        onPointerMove: (event: PointerEvent) => (event.movementX || event.movementY) && item !== active && setChosen(item.id),
        onClick: (event: MouseEvent) => choose(item, event),
      }) as const,
  }
}

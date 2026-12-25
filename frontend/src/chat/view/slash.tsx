import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import type { Composer, SlashItem } from '../../core/module'
import { slot } from '../../core/registry'
import { useList } from '../../ui/list'

interface Shown extends SlashItem {
  group: string
}

const MOST = 8

/** What `/` at the start of a message offers: prompts, skills, whatever modules add. A name that is written out is taken with the space behind it. */
export function useSlash(composer: Composer) {
  const [items, setItems] = useState<Shown[] | null>(null)
  const [isLoading, setLoading] = useState(false)
  const round = useRef(0)
  useEffect(() => () => void round.current++, [])

  const close = () => {
    round.current++
    setItems(null)
    setLoading(false)
  }
  const choose = (item: Shown) => {
    close()
    composer.write('', 'all')
    item.run(composer)
  }
  const list = useList(items ?? [], choose)

  const look = async (text: string) => {
    const wanted = /^\/(\S*)$/.exec(text)?.[1]
    const fills = slot('slash')
    if (wanted === undefined || !fills.length) {
      const named = items?.find(({ name }) => text === `/${name} `)
      if (!named) return void (items && close())
      choose(named)
      if (composer.text()) composer.write(' ') // more is about to follow the words of a prompt
      return
    }
    const mine = ++round.current
    setLoading(true)
    const found = await Promise.all(
      fills.map(async fill => {
        try {
          return (await fill.find(wanted)).map(item => ({ ...item, id: `${fill.id}/${item.id}`, group: fill.name }))
        } catch {
          return [] // one source that fails must not take the others away
        }
      }),
    )
    if (mine !== round.current) return
    setItems(found.flatMap(some => some.slice(0, MOST)))
    setLoading(false)
  }

  /** True when the key was for the list. */
  const onKeyDown = (event: KeyboardEvent): boolean => {
    if (isLoading && event.key === 'Enter') {
      event.preventDefault() // nobody can have chosen what is not there yet
      return true
    }
    if (!items?.length) return false
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      close()
    } else if (event.key === 'Tab' && list.active) {
      event.preventDefault()
      choose(list.active)
    } else list.onKeyDown(event)
    return event.defaultPrevented
  }

  // It stays a field for text of many lines, so it does not become a combobox.
  const { onKeyDown: _own, role: _role, 'aria-expanded': _open, ...input } = list.input
  return { items, list, look, onKeyDown, input: items?.length ? input : {} }
}

export function Slash({ items, list }: Pick<ReturnType<typeof useSlash>, 'items' | 'list'>) {
  if (!items?.length) return null
  return (
    <div className="slash">
      <div {...list.list} aria-label="Commands">
        {items.map((item, index) => (
          <div key={item.id}>
            {item.group !== items[index - 1]?.group && (
              <div className="menu-title" role="presentation">
                {item.group}
              </div>
            )}
            {/* The focus stays in the text. */}
            {/* oxlint-disable-next-line jsx-a11y/no-static-element-interactions */}
            <div {...list.option(item)} className="menu-item" onMouseDown={event => event.preventDefault()}>
              <span>/{item.name}</span>
              <span className="grow muted cut">{item.note}</span>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

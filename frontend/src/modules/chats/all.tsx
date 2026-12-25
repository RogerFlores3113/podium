import { useMemo, useState } from 'react'
import { sentence } from '../../api/client'
import { dataOf, useData, useEach } from '../../api/data'
import { chatItems } from '../../chat/menu'
import { addressOf } from '../../chat/open'
import { ago, many } from '../../core/format'
import { useStaying } from '../../core/leaving'
import { Link } from '../../core/router'
import { toast } from '../../core/toasts'
import { SidebarButton } from '../../shell/sidebar'
import { Button } from '../../ui/button'
import { Segments } from '../../ui/fields'
import { MenuButton } from '../../ui/menu'
import { Nothing, Page, Problem, Rows } from '../../ui/page'
import { titleOf } from './actions'

type Which = 'open' | 'archived'

/** Every chat there is, to look through and to tidy up. */
export function AllChats() {
  const [which, setWhich] = useState<Which>('open')
  return (
    <>
      <header className="bar">
        <SidebarButton />
      </header>
      <Page
        title="Chats"
        action={<Segments<Which> label="Which chats" value={which} onChange={setWhich} options={[{ value: 'open', name: 'Open' }, { value: 'archived', name: 'Archived' }]} />}
      >
        <List key={which} archived={which === 'archived'} />
      </Page>
    </>
  )
}

function List({ archived }: { archived: boolean }) {
  const { data, error, again } = useData('GET /chats', { archived })
  const [pages, setPages] = useState<{ archived: boolean; before: string }[]>([])
  const older = useEach('GET /chats', pages)
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [busy, setBusy] = useState(false)

  const all = useMemo(() => {
    const known = new Set<string>()
    // A chat can have moved to the first page while older pages were open.
    return [...(data?.pinned ?? []), ...(data?.chats ?? []), ...older.flatMap(page => page.data?.chats ?? [])].filter(({ id }) => !known.has(id) && known.add(id))
  }, [data, older])
  const chats = useStaying(all)!

  const last = older.at(-1)?.data ?? data
  const loadMore = async () => {
    setBusy(true)
    try {
      const page = { archived, before: last!.chats.at(-1)!.updated_at }
      await dataOf('GET /chats', page)
      setPages(now => [...now, page])
    } catch (failed) {
      toast(sentence(failed), { bad: true })
    }
    setBusy(false)
  }
  const chosen = chats.filter(({ id }) => selected.has(id))
  const toggle = (id: string) => setSelected(now => new Set(now.has(id) ? [...now].filter(other => other !== id) : [...now, id]))

  if (error && !data) return <Problem error={error} again={again} />
  if (!data) return null
  if (!chats.length) return <Nothing>{archived ? 'No chat is archived.' : 'No chats yet.'}</Nothing>
  return (
    <>
      <div className="chats-head">
        <label className="check">
          <input
            type="checkbox"
            className="checkbox"
            checked={chosen.length === chats.length}
            onChange={() => setSelected(new Set(chosen.length === chats.length ? [] : chats.map(({ id }) => id)))}
          />
          <span className="muted small">{chosen.length ? `${many(chosen.length, 'chat')} selected` : 'Select all'}</span>
        </label>
        {chosen.length > 0 && (
          <div className="row-end">
            {chatItems(chosen)
              .filter(item => typeof item === 'object' && 'run' in item)
              .map(item => (
                <Button key={item.name} small kind={item.danger ? 'danger' : 'plain'} onClick={item.run}>
                  {item.name}
                </Button>
              ))}
          </div>
        )}
      </div>
      <Rows label="Chats">
        {chats.map(chat => (
          <div key={chat.id} className="row" role="listitem">
            <input type="checkbox" className="checkbox" aria-label={`Select ${titleOf(chat)}`} checked={selected.has(chat.id)} onChange={() => toggle(chat.id)} />
            <Link to={addressOf(chat.id)} className="row-words plain cut">
              {titleOf(chat)}
            </Link>
            <span className="row-note">{ago(chat.updated_at)}</span>
            <MenuButton small align="end" label={`Menu of ${titleOf(chat)}`} items={() => chatItems([chat])} />
          </div>
        ))}
      </Rows>
      {last?.more && (
        <Button className="more" busy={busy} onClick={loadMore}>
          Show older chats
        </Button>
      )}
    </>
  )
}

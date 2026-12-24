import { useEffect, useMemo, useState } from 'react'
import { call, sentence } from '../../api/client'
import { changed, useData } from '../../api/data'
import type { ImportOut } from '../../api/schema'
import { forgetChats } from '../../chat/open'
import { ago, many } from '../../core/format'
import { useMe } from '../../core/me'
import { Link } from '../../core/router'
import { useStore } from '../../core/store'
import { toast } from '../../core/toasts'
import { Button, IconButton } from '../../ui/button'
import { CopyButton } from '../../ui/copy'
import { confirm } from '../../ui/dialog'
import { MenuButton } from '../../ui/menu'
import { Page, Problem, Row, Rows, Section } from '../../ui/page'
import { pickFiles } from '../../ui/pick'
import { bringIn, follow, sending, type Sending } from './coming'
import { download } from './download'
import { isOpen, type Here } from './offers'
import { Review } from './review'

const SOURCES: Record<ImportOut['source'], string> = { chatgpt: 'ChatGPT', claude: 'Claude', podium: 'Podium' }

export function DataPage() {
  const { abilities } = useMe()
  return (
    <Page title="Your data">
      <Imports />
      <Section title="Take it with you">
        <Rows>
          <Row
            title="Everything in one file"
            note="Chats to read and to import again, files, projects, prompts, skills, memories and settings. Keys and sign-ins stay here."
          >
            <Button small onClick={() => void download('Podium export.zip', '/export')}>
              Download
            </Button>
          </Row>
          {abilities.mcp_programs && (
            <Row
              title="A backup of this Podium"
              note={
                <>
                  Run <code>podium backup</code> in a terminal, and <code>podium restore</code> to go back to it, also on another computer. API keys only
                  come along with <code>--with-key</code>, and modules of your own do not.
                </>
              }
            >
              <CopyButton text={() => 'podium backup'} label="Copy podium backup" />
            </Row>
          )}
        </Rows>
      </Section>
      <Section title="Start over">
        <Rows>
          <Row title="All chats" note="With the files in them. Projects, the files in your library, and memories stay.">
            <Button small kind="danger" onClick={() => void deleteChats()}>
              Delete
            </Button>
          </Row>
        </Rows>
      </Section>
    </Page>
  )
}

async function deleteChats(): Promise<void> {
  const text = 'Also those in projects and in the archive. They cannot be brought back.'
  if (!(await confirm({ title: 'Delete all chats?', text, action: 'Delete all chats', danger: true }))) return
  try {
    await call('DELETE /chats')
    forgetChats()
    toast('All chats deleted.')
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
  changed('/chats', '/projects')
}

function Imports() {
  const { data, error, again } = useData('GET /imports')
  const coming = useStore(sending)
  const [reviewed, setReviewed] = useState<string | null>(null)
  const here = useHere()
  const working = data?.find(({ state }) => state === 'working')?.id
  useEffect(() => void (working && follow(working)), [working])
  const review = data?.find(({ id }) => id === reviewed)
  const isBusy = Boolean(working || (coming && !coming.problem))

  const choose = async () => {
    const [file] = await pickFiles({ accept: '.zip,.json' })
    if (file) await bringIn(file)
  }

  return (
    <Section
      title="Bring chats along"
      note="From ChatGPT, Claude or another Podium. Ask there for your data, and choose that file here."
      action={
        <Button kind="primary" small disabled={isBusy} onClick={() => void choose()}>
          Choose a file
        </Button>
      }
    >
      <details className="detail section-note">
        <summary>Where to find the export</summary>
        <ul>
          <li>ChatGPT: Settings, Data controls, Export data. A link comes by email.</li>
          <li>Claude: Settings, Privacy, Export data. A link comes by email.</li>
          <li>Podium: Settings, Your data, Everything in one file.</li>
        </ul>
      </details>
      {error && !data && <Problem error={error} again={again} />}
      {(coming || Boolean(data?.length)) && (
        <Rows label="Imports">
          {coming && <OnItsWay file={coming} />}
          {data?.map(one => (
            <Row key={one.id} item title={<span className="cut-block">{one.file_name}</span>} note={<Note of={one} />}>
              {one.offers.some(offer => here && isOpen(offer, here)) && (
                <Button small onClick={() => setReviewed(one.id)}>
                  Review settings
                </Button>
              )}
              <MenuButton small align="end" label={`Menu of ${one.file_name}`} items={() => [{ name: 'Remove', danger: true, run: () => void remove(one) }]} />
            </Row>
          ))}
        </Rows>
      )}
      {review && here && <Review offers={review.offers} here={here} onClose={() => setReviewed(null)} />}
    </Section>
  )
}

/** What an offer is compared with. */
function useHere(): Here | null {
  const { settings } = useMe()
  const { data: projects } = useData('GET /projects')
  const { data: skills } = useData('GET /skills')
  return useMemo(() => projects && skills ? { settings, projects, skills } : null, [settings, projects, skills])
}

function OnItsWay({ file: { name, progress, problem, stop } }: { file: Sending }) {
  const way = progress < 1 ? `Sending ${Math.round(progress * 100)}%` : 'Podium is looking at it…'
  return (
    <Row item title={<span className="cut-block">{name}</span>} note={problem ? <span className="bad">{problem}</span> : way}>
      <IconButton small icon="close" label={problem ? `Remove ${name}` : `Stop sending ${name}`} onClick={stop} />
    </Row>
  )
}

function Note({ of }: { of: ImportOut }) {
  const from = SOURCES[of.source]
  if (of.state === 'working') return `${from} · Reading, ${many(of.chats, 'chat')} so far`
  const came = [
    [of.chats, 'chat'],
    [of.files, 'file'],
    [of.projects, 'project'],
    [of.prompts, 'prompt'],
    [of.skills, 'skill'],
  ] as const
  const words = came.filter(([count]) => count > 0).map(([count, name]) => many(count, name))
  return (
    <>
      {[from, words.join(', ') || (of.error ? 'Nothing came along' : 'Nothing new in it'), ago(of.created_at)].join(' · ')}
      {of.memories > 0 && (
        <>
          <br />
          <Link to="/settings/memory">{many(of.memories, 'memory', 'memories')}</Link> came along. Models hear of them once you agree.
        </>
      )}
      {of.unreadable > 0 && (
        <>
          <br />
          {many(of.unreadable, 'chat')} could not be read.
        </>
      )}
      {of.error && (
        <>
          <br />
          <span className="bad">{of.error}</span>
        </>
      )}
    </>
  )
}

async function remove({ id, file_name, chats }: ImportOut): Promise<void> {
  const text = chats
    ? `The chats that came with it are deleted for good, also where you have gone on with them. Projects, prompts, skills and memories stay.`
    : 'Only this line goes. No chats came with it.'
  if (!(await confirm({ title: `Remove ${file_name}?`, text, action: 'Remove', danger: true }))) return
  try {
    await call('DELETE /imports/{import_id}', { import_id: id })
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
  changed('/imports', '/chats', '/files', '/projects')
}

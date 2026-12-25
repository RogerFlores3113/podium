import { useEffect, useState, type ReactNode } from 'react'
import { useData } from '../../api/data'
import type { FileOut } from '../../api/schema'
import type { Project } from '../../api/types'
import { addressOf } from '../../chat/open'
import { wayOf } from '../../chat/view/composer'
import { openPanel } from '../../core/layout'
import { useStaying } from '../../core/leaving'
import { Link } from '../../core/router'
import { useStore } from '../../core/store'
import { Button, IconButton } from '../../ui/button'
import { useDrop } from '../../ui/drop'
import { TextField } from '../../ui/fields'
import { MenuButton } from '../../ui/menu'
import { Nothing, Problem, Row, Rows, Section } from '../../ui/page'
import { pickFiles } from '../../ui/pick'
import { itemsFor } from './actions'
import { placeOf, useFiles } from './everywhere'
import { filesIn } from './intake'
import { arriving, keep, type Arriving } from './keep'
import { about, isCalled } from './kinds'
import { Mark } from './mark'

const LOOK_MS = 1500
const MANY = 12 // from here on a list has to be searched

/** Files of a project, or with null those of the library. */
export function FileList({ project, nothing }: { project: string | null; nothing: string }) {
  const { data, error, again } = useData('GET /files', project ? { project_id: project } : {})
  const files = useStaying(data)
  const [text, setText] = useState('')
  const all = useStore(arriving)
  const coming = all.filter(one => one.project === project)
  // The server lists a file as soon as it has it, and until it is read the upload is not over.
  const isDouble = (file: FileOut) => file.status === 'processing' && coming.some(({ name }) => name === file.name)
  useReading(data, again)

  if (!files) return error && <Problem error={error} again={again} />
  if (!files.length && !coming.length) return <Nothing>{nothing}</Nothing>
  const found = files.filter(file => !isDouble(file) && isCalled(file, text))
  return (
    <>
      {(files.length > MANY || text) && <TextField label="Search files" hideLabel placeholder="Search files" value={text} onChange={setText} />}
      <Rows label="Files">
        {coming.map(one => (
          <Coming key={one.id} file={one} />
        ))}
        {found.map(file => (
          <FileRow key={file.id} file={file} />
        ))}
      </Rows>
      {text.trim() && !found.length && <Nothing>No file is called that.</Nothing>}
    </>
  )
}

/** Asks again for as long as Podium is still reading one of them. */
function useReading(files: FileOut[] | undefined, again: () => void): void {
  const isReading = files?.some(({ status }) => status === 'processing') ?? false
  useEffect(() => {
    if (!isReading) return
    const timer = setInterval(again, LOOK_MS)
    return () => clearInterval(timer)
  }, [isReading, again])
}

/** Files of all chats, newest first. */
export function ChatFiles() {
  const [text, setText] = useState('')
  const { files, isLooking, hasMore, more, error, again } = useFiles(text, true)
  useReading(files, again)
  if (!files) return error && <Problem error={error} again={again} />
  const isNothing = !files.length && !isLooking && !error
  if (isNothing && !text) return <Nothing>What you attach in chats, and what models make there, is listed here.</Nothing>
  return (
    <>
      <TextField label="Search files" hideLabel placeholder="Search files" value={text} onChange={setText} />
      <Rows label="Files">
        {files.map(file => (
          <FileRow key={file.id} file={file} place={<Link to={addressOf(file.chat_id!)}>{placeOf(file)}</Link>} />
        ))}
      </Rows>
      {isNothing && <Nothing>No file is called that.</Nothing>}
      {error && <Problem error={error} again={again} />}
      {hasMore && !error && (more ? (
        <Button className="more" aria-busy={isLooking} onClick={more}>
          Show more
        </Button>
      ) : (
        <Nothing>There are more. Search to find them.</Nothing>
      ))}
    </>
  )
}

function FileRow({ file, place }: { file: FileOut; place?: ReactNode }) {
  return (
    <Row
      item
      start={<Mark file={file} />}
      title={
        <button type="button" className="row-link cut-block" onClick={() => openPanel('file', file.id)}>
          {file.name}
        </button>
      }
      note={
        <>
          {about(file)}
          {file.status === 'processing' && ' · Podium is reading it'}
          {place && <> · {place}</>}
          {file.error && <span className={file.status === 'error' ? 'file-error bad' : 'file-error'}>{file.error}</span>}
        </>
      }
    >
      <MenuButton small align="end" label={`Menu of ${file.name}`} items={() => itemsFor(file)} />
    </Row>
  )
}

function Coming({ file: { name, progress, problem, stop } }: { file: Arriving }) {
  return (
    <Row item title={<span className="cut-block">{name}</span>} note={problem ? <span className="bad">{problem}</span> : wayOf(progress)}>
      <IconButton small icon="close" label={problem ? `Remove ${name}` : `Stop adding ${name}`} onClick={stop} />
    </Row>
  )
}

/** On the page of a project. */
export function ProjectFiles({ project }: { project: Project }) {
  const drop = useDrop(data => keep(filesIn(data), project.id))
  return (
    <div className="files-place" {...drop.events}>
      <Section
        title="Files"
        action={
          <Button small onClick={() => void pickFiles({ multiple: true }).then(files => keep(files, project.id))}>
            Add files
          </Button>
        }
      >
        <FileList project={project.id} nothing="Every chat in this project can look things up in the files you add here." />
      </Section>
      {drop.isOver && <div className="drop">Drop them here</div>}
    </div>
  )
}

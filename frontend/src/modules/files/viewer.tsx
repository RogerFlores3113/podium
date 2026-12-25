import { useEffect, useMemo, useState } from 'react'
import { call, open, type ApiError } from '../../api/client'
import { useData } from '../../api/data'
import type { FileOut, FileText } from '../../api/schema'
import { fileAddress } from '../../chat/files'
import { PictureActions } from '../../chat/view/parts'
import { me } from '../../core/me'
import { Lines } from '../../markdown/code'
import { Markdown } from '../../markdown/render'
import { PanelHead } from '../../shell/panel'
import { IconButton } from '../../ui/button'
import { Segments } from '../../ui/fields'
import { Nothing, Problem } from '../../ui/page'
import { pageWith, RunningPage } from '../preview/page'
import { download } from './actions'
import { about, endingOf } from './kinds'
import { beginning, sheetsOf } from './table'
import { Tables } from './tables'

const LOOK_MS = 1000
const LONGEST = 200_000 // characters. More would hold up the page, and nobody reads them here
const MOST_CELLS = 10_000
const ONLY_PART = 'Only the beginning is shown. Download the file to see all of it.'

/** A file beside the chat. */
export function FileViewer({ value }: { value: unknown }) {
  const { data: file, error, again } = useData('GET /files/{file_id}', { file_id: String(value) })
  const isReading = file?.status === 'processing'
  useEffect(() => {
    if (!isReading) return
    const timer = setInterval(again, LOOK_MS)
    return () => clearInterval(timer)
  }, [isReading, again])
  const isGone = error?.status === 404 // deleted in another window, while this one still has it
  if (file && !isGone) return <Viewer key={file.id} file={file} />
  return (
    <>
      <PanelHead title={file?.name ?? 'File'} />
      <div className="panel-body">{error && <Problem error={error} again={again} />}</div>
    </>
  )
}

/** What there is to see: the file itself, and the text that models get to read. */
type Look = 'itself' | 'text'

/** What the first of the two is called, for files that have both. */
function nameOfItself({ kind, name }: FileOut): string | null {
  if (kind === 'pdf') return 'Pages'
  if (isTable(name)) return 'Table'
  return kind === 'text' && (isPage(name) || /^(md|markdown)$/.test(endingOf(name))) ? 'Preview' : null
}

const isPage = (name: string) => /^(html?|xhtml|svg)$/.test(endingOf(name))
const isTable = (name: string) => /^(csv|tsv|xlsx)$/.test(endingOf(name))

function Viewer({ file }: { file: FileOut }) {
  const itself = nameOfItself(file)
  const [look, setLook] = useState<Look>('itself')
  return (
    <>
      <PanelHead title={file.name} note={about(file)}>
        {itself && (
          <Segments<Look>
            label="Show"
            value={look}
            onChange={setLook}
            options={[
              { value: 'itself', name: itself },
              { value: 'text', name: 'Text' },
            ]}
          />
        )}
        {file.kind === 'image' ? <PictureActions id={file.id} name={file.name} file={file} /> : <IconButton icon="download" label="Download" onClick={() => download(file)} />}
      </PanelHead>
      {file.error && <p className="file-remark muted">{file.error}</p>}
      <Contents file={file} look={look} />
    </>
  )
}

function Contents({ file, look }: { file: FileOut; look: Look }) {
  const { id, name, kind, mime, status } = file
  // Browsers show no PDF in a sandbox. The server sends it with a policy that lets nothing in it run.
  // oxlint-disable-next-line react/iframe-missing-sandbox
  if (kind === 'pdf' && look === 'itself') return <iframe className="file-frame" title={name} src={fileAddress(id)} />
  if (isPage(name) && file.tokens !== null && look === 'itself') return <PageFile file={file} />
  if (isTable(name) && file.tokens !== null && look === 'itself') return <TableFile file={file} />
  if (kind === 'image') {
    return (
      <a className="file-picture" href={fileAddress(id)} target="_blank" rel="noreferrer">
        <img src={fileAddress(id)} alt={name} />
      </a>
    )
  }
  return (
    <div className="panel-body">
      {/* Nobody can caption the files of other people for them. */}
      {/* oxlint-disable-next-line jsx-a11y/media-has-caption */}
      {kind === 'audio' && <audio controls src={fileAddress(id)} />}
      {/* oxlint-disable-next-line jsx-a11y/media-has-caption */}
      {mime.startsWith('video/') && <video controls src={fileAddress(id)} />}
      {status === 'processing' ? <p className="muted">Podium is reading this file…</p> : file.tokens !== null && <Text file={file} look={look} />}
      {status !== 'processing' && file.tokens === null && kind === 'other' && !mime.startsWith('video/') && !file.error && (
        <Nothing>Podium cannot show this kind of file. Download it to open it.</Nothing>
      )}
    </div>
  )
}

function PageFile({ file: { id, name } }: { file: FileOut }) {
  const { data, error } = useLoaded(loadSource, id)
  if (error) return <Problem error={error} />
  return data === undefined ? null : <RunningPage title={name} html={endingOf(name) === 'svg' ? pageWith(data) : data} />
}

function TableFile({ file: { id, name } }: { file: FileOut }) {
  const { data, error } = useLoaded(loadText, id)
  const text = data?.text ?? ''
  const isLong = text.length > LONGEST
  // Half of a number would be a wrong one, so it ends with a whole row.
  const sheets = useMemo(() => sheetsOf(name, isLong ? text.slice(0, text.lastIndexOf('\n', LONGEST) + 1) : text), [name, text, isLong])
  const shown = useMemo(() => beginning(sheets, MOST_CELLS), [sheets])
  if (error) return <Problem error={error} />
  if (!data) return <p className="panel-body muted">Loading…</p>
  const isPart = isLong || shown.some(({ rows }, index) => rows.length < sheets[index]!.rows.length)
  return (
    // It scrolls in both directions, with the keyboard too.
    // oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <div className="file-table" tabIndex={0}>
      <Tables sheets={shown} />
      {isPart && <p className="muted">{ONLY_PART}</p>}
    </div>
  )
}

function Text({ file, look }: { file: FileOut; look: Look }) {
  const { id, name, kind } = file
  const { data, error } = useLoaded(loadText, id)
  const shown = useMemo(() => (data ? wholeText(data).slice(0, LONGEST) : ''), [data])
  const isCode = kind === 'text' && !/^(txt|text|)$/.test(endingOf(name))
  const code = useMemo(() => ({ text: shown, language: isCode ? endingOf(name) : '', open: false }), [shown, isCode, name])
  if (error) return <Problem error={error} />
  if (!data) return <p className="muted">Loading…</p>
  if (!shown.trim()) return <p className="muted">There is no text in this file.</p>
  return (
    <>
      {look === 'itself' && nameOfItself(file) ? (
        <Markdown text={shown} live={false} />
      ) : isCode ? (
        <div className="code bare">
          <Lines code={code} />
        </div>
      ) : (
        <div className="file-text">{shown}</div>
      )}
      {wholeText(data).length > LONGEST && <p className="muted">{ONLY_PART}</p>}
    </>
  )
}

/** Page by page, where a file has pages. */
function wholeText({ text, pages }: FileText): string {
  return pages && pages.length > 1 ? pages.map((page, index) => `Page ${index + 1}\n\n${page.trim()}`).join('\n\n\n') : text
}

type Load<T> = (file_id: string, signal: AbortSignal) => Promise<T>

const loadText: Load<FileText> = (file_id, signal) => call('GET /files/{file_id}/text', { file_id, signal })
const loadSource: Load<string> = async (file_id, signal) =>
  (await open('GET /files/{file_id}/content', { file_id, key: me.get()?.files_key, signal })).text()

/** Not with useData, which would keep every long text for as long as the window is open. */
function useLoaded<T>(load: Load<T>, file_id: string): { data?: T; error?: ApiError } {
  const [state, setState] = useState<{ data?: T; error?: ApiError }>({})
  useEffect(() => {
    const stop = new AbortController()
    load(file_id, stop.signal).then(
      data => setState({ data }),
      (error: ApiError) => stop.signal.aborted || setState({ error }),
    )
    return () => stop.abort()
  }, [load, file_id])
  return state
}

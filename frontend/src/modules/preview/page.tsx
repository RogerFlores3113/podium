import { useState } from 'react'
import { current } from '../../chat/open'
import { many } from '../../core/format'
import { makeRoom } from '../../core/layout'
import { createOwn } from '../../core/me'
import { useStore } from '../../core/store'
import { Button } from '../../ui/button'
import { Sandbox, type PageNews } from '../../ui/sandbox'

/** Sites a person let the pages of one chat load from. Forgotten with the window. */
const allowed = createOwn<ReadonlyMap<string, readonly string[]>>(new Map())
const NONE: readonly string[] = []
/** The server allows no more for one page. */
const MOST_SITES = 20

/** A running page. What it is missing, and what goes wrong on it, stands below. */
export function RunningPage({ title, html }: { title: string; html: string }) {
  const chat = useStore(current)
  const place = chat?.id ?? ''
  const sites = useStore(allowed, now => now.get(place)) ?? NONE
  const [wanted, setWanted] = useState(NONE)
  const [problem, setProblem] = useState('')
  const missing = wanted.filter(site => !sites.includes(site))

  const hear = (news: PageNews) => {
    if ('problem' in news) return setProblem(now => now || news.problem) // the first one is the cause of most others
    const site = siteOf(news.blocked)
    if (site) setWanted(now => (now.includes(site) || now.length >= MOST_SITES ? now : [...now, site]))
  }
  const allow = () => {
    setProblem('')
    allowed.set(now => new Map(now).set(place, [...missing, ...sites].slice(0, MOST_SITES)))
  }
  const askForFix = () => {
    const { composer } = chat!
    makeRoom()
    composer.write(`The page has an error: ${problem}\nPlease fix it.`, composer.state.get().blank ? 'all' : 'cursor')
    composer.focus()
  }

  return (
    <>
      <Sandbox title={title} html={html} sites={sites} onNews={hear} />
      {missing.length > 0 ? (
        <div className="page-news" role="status">
          <p>
            This page wants to load from <strong>{missing.join(', ')}</strong>. Until you allow it, nothing leaves this window.
          </p>
          <Button small onClick={allow}>
            Allow {many(missing.length, 'site')}
          </Button>
        </div>
      ) : (
        problem && (
          <div className="page-news" role="status">
            <p>This page has an error: {problem}</p>
            {chat && (
              <Button small onClick={askForFix}>
                Ask for a fix
              </Button>
            )}
          </div>
        )
      )}
    </>
  )
}

/** Only whole sites with a safe connection can be allowed. */
function siteOf(address: string): string | null {
  try {
    const { protocol, host, port } = new URL(address)
    return protocol === 'https:' && !port ? host : null
  } catch {
    return null // "inline" and the like
  }
}

const ALONE = '<!doctype html><style>html,body{height:100%;margin:0}body{display:grid;place-items:center}svg{max-width:100%;max-height:100%}</style>'

/** A drawing as a page of its own. */
export const pageWith = (drawing: string): string => ALONE + drawing

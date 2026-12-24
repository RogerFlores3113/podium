import { useEffect, useLayoutEffect, useRef } from 'react'

/** An error on the page, or the address of something it was not allowed to load. */
export type PageNews = { problem: string } | { blocked: string }

const LONGEST = 300

interface PageProps {
  title: string
  html: string
  onNews?(news: PageNews): void
}

/** Runs a page that somebody else wrote. It cannot reach Podium, nor any site but the ones in `sites`. */
export function Sandbox({ sites = [], ...page }: PageProps & { sites?: readonly string[] }) {
  const address = `/preview${sites.length ? `?${new URLSearchParams(sites.map(site => ['site', site]))}` : ''}`
  return <Frame key={address + page.html} address={address} {...page} /> // another page begins from nothing
}

function Frame({ title, html, address, onNews }: PageProps & { address: string }) {
  const frame = useRef<HTMLIFrameElement>(null)
  const tell = useRef(onNews)
  useEffect(() => {
    tell.current = onNews
  })
  useLayoutEffect(() => {
    let isSent = false
    const heard = ({ source, data }: MessageEvent) => {
      const page = frame.current?.contentWindow
      if (!page || source !== page) return // its origin is "null", as is that of every other sandbox
      if (data?.ready === true && !isSent) {
        isSent = true
        page.postMessage({ html }, '*')
      } else if (typeof data?.problem === 'string') tell.current?.({ problem: data.problem.replace(/^Uncaught /, '').slice(0, LONGEST) })
      else if (typeof data?.blocked === 'string') tell.current?.({ blocked: data.blocked })
    }
    window.addEventListener('message', heard)
    return () => window.removeEventListener('message', heard)
  }, [html])
  return <iframe ref={frame} className="sandbox" title={title} src={address} sandbox="allow-scripts allow-forms" />
}

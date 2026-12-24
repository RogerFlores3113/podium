// Finds the words in code that get a colour. The library is loaded when the first code is shown.
import type { HLJSApi, LanguageFn } from 'highlight.js'
import { useEffect } from 'react'
import { createStore, useStore } from '../core/store'

/** From one place in the code to another, and what stands there: "keyword", "string", "comment". */
export type Colour = [from: number, to: number, name: string]

type Loader = () => Promise<{ default: LanguageFn }>

/** Languages beside the 37 common ones, by the names people write behind the fence. */
const MORE: Record<string, Loader> = {
  apache: () => import('highlight.js/lib/languages/apache'),
  clojure: () => import('highlight.js/lib/languages/clojure'),
  cmake: () => import('highlight.js/lib/languages/cmake'),
  dart: () => import('highlight.js/lib/languages/dart'),
  dockerfile: () => import('highlight.js/lib/languages/dockerfile'),
  elixir: () => import('highlight.js/lib/languages/elixir'),
  erlang: () => import('highlight.js/lib/languages/erlang'),
  fsharp: () => import('highlight.js/lib/languages/fsharp'),
  groovy: () => import('highlight.js/lib/languages/groovy'),
  haskell: () => import('highlight.js/lib/languages/haskell'),
  http: () => import('highlight.js/lib/languages/http'),
  julia: () => import('highlight.js/lib/languages/julia'),
  latex: () => import('highlight.js/lib/languages/latex'),
  lisp: () => import('highlight.js/lib/languages/lisp'),
  matlab: () => import('highlight.js/lib/languages/matlab'),
  nginx: () => import('highlight.js/lib/languages/nginx'),
  nix: () => import('highlight.js/lib/languages/nix'),
  ocaml: () => import('highlight.js/lib/languages/ocaml'),
  powershell: () => import('highlight.js/lib/languages/powershell'),
  prolog: () => import('highlight.js/lib/languages/prolog'),
  protobuf: () => import('highlight.js/lib/languages/protobuf'),
  scala: () => import('highlight.js/lib/languages/scala'),
  verilog: () => import('highlight.js/lib/languages/verilog'),
  vhdl: () => import('highlight.js/lib/languages/vhdl'),
  vim: () => import('highlight.js/lib/languages/vim'),
  x86asm: () => import('highlight.js/lib/languages/x86asm'),
}
const OTHER_NAMES: Record<string, string> = {
  asm: 'x86asm',
  clj: 'clojure',
  docker: 'dockerfile',
  ex: 'elixir',
  'f#': 'fsharp',
  hs: 'haskell',
  jl: 'julia',
  ml: 'ocaml',
  proto: 'protobuf',
  ps1: 'powershell',
  pwsh: 'powershell',
  tex: 'latex',
}

/** Longer code is not coloured: it would hold up the page for longer than colours are worth. */
const LONGEST = 80_000

type FindColours = (code: string) => Colour[]
const ready = createStore<ReadonlyMap<string, FindColours>>(new Map())
let common: Promise<HLJSApi> | null = null

/** Loads what colours this language, or without one only the common languages. */
export async function loadColours(language = ''): Promise<void> {
  common ??= import('highlight.js/lib/common').then(module => module.default)
  const api = await common
  const name = OTHER_NAMES[language] ?? language
  if (!language || ready.get().has(language)) return
  if (!api.getLanguage(name) && MORE[name]) api.registerLanguage(name, (await MORE[name]()).default)
  if (!api.getLanguage(name)) return
  const find: FindColours = code => (code.length > LONGEST ? [] : coloursOf(api.highlight(code, { language: name, ignoreIllegals: true }).value))
  ready.set(now => new Map(now).set(language, find))
}

/** What stands after the fence: "TSX title=x" and "python{1,3}" name a language too. */
export const languageOf = (info: string | undefined): string => (info ?? '').split(/[\s,{]/)[0]!.toLowerCase()

/** Finds the colours of code in this language. Null while it is not loaded, and for languages nobody knows. */
export function useColours(language: string): FindColours | null {
  const find = useStore(ready, now => now.get(language) ?? null)
  useEffect(() => {
    if (language) void loadColours(language).catch(() => {}) // without colours the code still reads well
  }, [language])
  return find
}

/** The library answers with HTML. Only the places are taken from it, so no HTML gets into the page. */
export function coloursOf(html: string): Colour[] {
  const found: Colour[] = []
  const open: string[] = []
  let at = 0
  for (const [piece, name] of html.matchAll(/<span class="hljs-([\w-]+)[^"]*">|<span[^>]*>|<\/span>|&[#\w]+;|[^<&]+/g)) {
    if (piece === '</span>') {
      open.pop()
    } else if (piece.startsWith('<')) {
      open.push(name ?? open.at(-1) ?? '')
    } else {
      const length = piece.startsWith('&') ? 1 : piece.length
      const colour = open.at(-1)
      const last = found.at(-1)
      if (colour && last && last[1] === at && last[2] === colour) last[1] = at + length
      else if (colour) found.push([at, at + length, colour])
      at += length
    }
  }
  return found
}

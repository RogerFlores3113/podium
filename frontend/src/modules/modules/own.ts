// Modules from the person's own folder. Nothing in a file runs before the person has switched it on, and a mistake in
// one costs that module and nothing else.
import type { ComponentType } from 'react'
import { API, call, sentence } from '../../api/client'
import type { OwnModule } from '../../api/types'
import { createOwn, me } from '../../core/me'
import type { Module } from '../../core/module'
import { modules, register } from '../../core/registry'
import { ui } from '../../core/settings'
import { podium } from './podium'
import { loadScript } from './script'
import { watched } from './watched'

const PREFIX = 'own/'
const NONE: string[] = []

/** The names of the files that are switched on. */
export const switchedOn = (): string[] => (me.get()?.abilities.modules ? ui('own', NONE) : NONE)

export const isOwn = (module: Module): boolean => module.id.startsWith(PREFIX)
export const ownId = (name: string): string => PREFIX + name
const nameOf = (module: Module) => module.id.slice(PREFIX.length)

/** What went wrong last, by the name of the file. */
export const problems = createOwn<ReadonlyMap<string, string>>(new Map())

const coming = new Set<string>()
const isHere = (name: string) => modules.get().some(module => module.id === ownId(name))

/** Loads what was switched on, and takes away what was switched off. */
export async function keepUp(): Promise<void> {
  const wanted = switchedOn()
  const isWanted = (name: string) => wanted.includes(name)
  for (const name of coming) if (!isWanted(name)) coming.delete(name)
  modules.set(now => now.filter(module => !isOwn(module) || isWanted(nameOf(module))))
  problems.set(now => new Map([...now].filter(([name]) => isWanted(name))))
  const missing = wanted.filter(name => !coming.has(name) && !isHere(name))
  if (!missing.length) return
  missing.forEach(name => coming.add(name))
  try {
    const files = new Map((await call('GET /modules')).modules.map(file => [file.name, file]))
    await Promise.all(missing.map(name => bringIn(name, files.get(name))))
  } catch (error) {
    for (const name of missing) lose(name, sentence(error))
  }
}

async function bringIn(name: string, file: OwnModule | undefined): Promise<void> {
  if (!file) return void coming.delete(name) // not in the folder any more
  try {
    const { default: made } = await loadScript(addressOf(file))
    const module = contained(name, typeof made === 'function' ? made(podium) : made)
    if (coming.delete(name)) register(module)
  } catch (error) {
    console.error(`The module ${name} could not be loaded`, error)
    lose(name, wordsOf(error))
  }
}

const addressOf = ({ name, version }: OwnModule): string =>
  `${API}/modules/${encodeURIComponent(name)}.js?v=${version}&key=${encodeURIComponent(me.get()?.files_key ?? '')}`

function lose(name: string, problem: string): void {
  if (coming.delete(name)) tell(name, problem)
}

function tell(name: string, problem: string): void {
  problems.set(now => (now.get(name) === problem ? now : new Map(now).set(name, problem)))
}

function wordsOf(error: unknown): string {
  const text = error instanceof Error ? error.message : String(error)
  // Browsers say it with the whole address, and there is a key in that.
  return text.includes('/modules/') ? 'The file could not be read, or it imports another one that is not there.' : text
}

/** The module with its functions and views wrapped: what they throw is told in the settings. */
function contained(name: string, made: unknown): Module {
  if (!isRecord(made) || !isRecord(made.fills)) throw new Error('It has to give back an object with "fills".')
  const onBroken = (error: unknown) => tell(name, wordsOf(error))
  const careful = (run: Run): Run => (...given) => {
    const failed = (error: unknown) => {
      console.error(`The module ${name} made a mistake`, error)
      onBroken(error)
    }
    try {
      const answer = run(...given)
      return answer instanceof Promise ? answer.catch(failed) : answer
    } catch (error) {
      failed(error)
    }
  }
  const withCare = (item: Record<string, unknown>) =>
    Object.fromEntries(Object.entries(item).map(([key, value]) => {
      if (key === 'view' && value) return [key, watched(value as ComponentType<object>, onBroken)]
      return [key, typeof value === 'function' ? careful(value as Run) : value]
    }))
  const fills = Object.entries(made.fills).map(([place, items]) => {
    if (!Array.isArray(items) || !items.every(isRecord)) throw new Error(`"${place}" has to be a list of objects.`)
    return [place, items.map((item, index) => ({ id: `${ownId(name)}/${index}`, ...withCare(item) }))]
  })
  const start = typeof made.start === 'function' ? careful(made.start as Run) : null
  return {
    id: ownId(name),
    name: typeof made.name === 'string' ? made.name : name,
    about: typeof made.about === 'string' ? made.about : '',
    fills: Object.fromEntries(fills),
    start: start === null ? undefined : () => {
      const stop = start()
      return typeof stop === 'function' ? careful(stop as Run) : () => {}
    },
  }
}

type Run = (...given: unknown[]) => unknown

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null

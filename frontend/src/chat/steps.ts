// What a model did before it answered, in as few words as possible.
import type { Part, ReasoningPart, SearchPart, ToolPart } from '../api/types'
import { duration, many } from '../core/format'
import { slot } from '../core/registry'

export type Step = ReasoningPart | ToolPart | SearchPart
export type Group = { at: number; steps: Step[] } | { at: number; part: Exclude<Part, Step> }

const isStep = (part: Part): part is Step => part.type === 'reasoning' || part.type === 'tool' || part.type === 'search'

/** Steps that follow each other become one group. `at` is the place of its first part in the message. */
export function groupsOf(parts: readonly Part[]): Group[] {
  const groups: Group[] = []
  for (const [at, part] of parts.entries()) {
    const last = groups.at(-1)
    if (!isStep(part)) groups.push({ at, part })
    else if (last && 'steps' in last) last.steps.push(part)
    else groups.push({ at, steps: [part] })
  }
  return groups
}

export interface Line {
  title: string
  note?: string
}

export function lineOf(step: Step): Line {
  if (step.type === 'reasoning') return { title: step.ms === null ? 'Thinking' : `Thought for ${duration(step.ms)}` }
  if (step.type === 'search') return { title: step.status === 'running' ? 'Searching the web' : 'Searched the web', note: step.query }
  const view = slot('toolView').find(fill => fill.tools.includes(step.name))
  const line = view?.line(step) ?? { title: step.title || step.name, note: step.server?.name }
  const end = ENDS[step.status]
  return end ? { ...line, note: line.note ? `${line.note} · ${end}` : end } : line
}

const ENDS: Partial<Record<ToolPart['status'], string>> = { error: 'did not work', denied: 'you declined', stopped: 'stopped' }

/** For the line of a tool: one title while it runs, another one when it is done. */
export function told(part: ToolPart, doing: string, done: string, note?: unknown): Line {
  return { title: part.status === 'done' ? done : doing, note: typeof note === 'string' ? note : undefined }
}

/** The one line that stands for all of them. */
export function summary(steps: Step[], isLive: boolean): Line {
  const last = steps.at(-1)!
  if (isLive) return last.type === 'tool' && last.status === 'approval' ? { title: 'Waiting for you', note: lineOf(last).title } : lineOf(last)
  if (steps.length === 1) return lineOf(last)
  const ms = steps.reduce((sum, step) => sum + (('ms' in step && step.ms) || 0), 0)
  const tools = steps.filter(step => step.type !== 'reasoning').length
  if (!tools) return { title: `Thought for ${duration(ms)}` }
  return { title: ms ? `Worked for ${duration(ms)}` : 'Worked on it', note: many(tools, 'step') }
}

/** Whether there is something to see behind the line. */
export function hasMore(steps: Step[]): boolean {
  return steps.some(step => (step.type === 'reasoning' ? step.text.trim() !== '' : step.type === 'tool'))
}

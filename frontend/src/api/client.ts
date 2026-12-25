// The one place that talks to Podium's server. Routes and shapes are checked against the backend by the compiler.
import type { Routes } from './schema'

export type Route = keyof Routes
export type Answer<R extends Route> = Routes[R]['answer']
export type Args<R extends Route> = Routes[R]['args'] & { signal?: AbortSignal }
/** The second argument can be left out where a route needs nothing. */
type Needed<R extends Route> = object extends Routes[R]['args'] ? [args?: Args<R>] : [args: Args<R>]

/** Set when the interface is served from somewhere else than the API. */
export const API = `${import.meta.env.VITE_API_URL ?? ''}/api`

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly kind: string,
    message: string, // for the person, as it is
    readonly detail = '',
    readonly extra: Readonly<Record<string, unknown>> = {},
  ) {
    super(message)
  }
}

type TokenSource = () => string | null | Promise<string | null>
let token: TokenSource = () => null
let whenSignedOut = () => {}

export function authorize(source: TokenSource, signedOut: () => void): void {
  token = source
  whenSignedOut = signedOut
}

export async function authorization(): Promise<Record<string, string>> {
  const value = await token()
  return value ? { Authorization: `Bearer ${value}` } : {}
}

/** Ask, and get the JSON answer. Failures are always an ApiError with a sentence that can be shown. */
export async function call<R extends Route>(route: R, ...[args]: Needed<R>): Promise<Answer<R>> {
  const response = await open(route, args)
  return (response.status === 204 ? undefined : await response.json()) as Answer<R>
}

/** Ask, and get the answer while it is still arriving. */
export async function open(route: Route, args: object = {}): Promise<Response> {
  const { body, signal, ...values } = args as { body?: unknown; signal?: AbortSignal } & Record<string, unknown>
  const [method, pattern] = route.split(' ') as [string, string]
  const path = pattern.replace(/\{(\w+)\}/g, (_, name: string) => {
    const value = values[name]
    delete values[name]
    return encodeURIComponent(String(value))
  })
  const isPacked = body instanceof FormData || body instanceof Blob // the browser says what is in it
  // Signing in says nothing about the session there is: a refused code must not end it.
  const session: Record<string, string> = route.endsWith('/session') ? {} : await authorization()
  const response = await reach(`${API}${path}${query(values)}`, {
    method,
    signal,
    headers: { ...session, ...(body && !isPacked ? { 'Content-Type': 'application/json' } : {}) },
    body: isPacked ? body : body === undefined ? undefined : JSON.stringify(body),
  })
  if (response.ok) return response
  throw await refusal(response, session)
}

async function refusal(response: Response, session: Record<string, string>): Promise<ApiError> {
  const problem = await problemIn(response)
  if (problem.status === 401 && session.Authorization) whenSignedOut()
  return problem
}

interface Sending {
  signal?: AbortSignal
  /** From 0 to 1. */
  onProgress?(part: number): void
}

/** Send a form with files. Unlike `call`, it can tell how much of it is out. */
export async function upload<R extends Route>(route: R, form: FormData, { signal, onProgress }: Sending = {}): Promise<Answer<R>> {
  const session = await authorization()
  signal?.throwIfAborted()
  const request = new XMLHttpRequest() // fetch has no way to follow what goes out
  request.open('POST', `${API}${route.slice('POST '.length)}`)
  for (const [name, value] of Object.entries(session)) request.setRequestHeader(name, value)
  request.upload.addEventListener('progress', ({ loaded, total }) => onProgress?.(total ? loaded / total : 0))
  const stop = () => request.abort()
  signal?.addEventListener('abort', stop)
  try {
    await new Promise<void>((done, failed) => {
      request.addEventListener('load', () => done())
      request.addEventListener('abort', () => failed(signal!.reason as Error))
      request.addEventListener('error', () => failed(offline()))
      request.send(form)
    })
  } finally {
    signal?.removeEventListener('abort', stop)
  }
  const response = new Response(request.status === 204 ? null : request.responseText, { status: request.status })
  if (!response.ok) throw await refusal(response, session)
  return (await response.json()) as Answer<R>
}

function query(values: Record<string, unknown>): string {
  const given = Object.entries(values).filter(([, value]) => value !== undefined && value !== null)
  return given.length ? `?${new URLSearchParams(given.map(([name, value]) => [name, String(value)]))}` : ''
}

/** A window that closes takes its requests with it, unless they say otherwise. */
let isClosing = false
if (typeof window !== 'undefined') {
  window.addEventListener('pagehide', () => (isClosing = true))
  window.addEventListener('pageshow', () => (isClosing = false))
}

async function reach(url: string, request: RequestInit): Promise<Response> {
  try {
    return await fetch(url, { ...request, keepalive: isClosing })
  } catch (error) {
    if (request.signal?.aborted) throw error
    throw offline()
  }
}

export const offline = () => new ApiError(0, 'offline', 'Podium does not answer. Check that it is still running.')

export async function problemIn(response: Response): Promise<ApiError> {
  try {
    const { kind, message, detail, ...extra } = ((await response.json()) as { error: Record<string, unknown> }).error
    return new ApiError(response.status, String(kind), String(message), String(detail ?? ''), extra)
  } catch {
    // Something between here and Podium answered, for example a proxy.
    return new ApiError(response.status, 'http', `Podium could not be reached (${response.status}).`)
  }
}

/** What to show for anything that was thrown. */
export function sentence(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Something went wrong in this window. Reload it and try again.'
}

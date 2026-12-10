// A small client for the Cinema API. Vite forwards /api/* to the backend (see vite.config.ts).

const TOKEN_KEY = 'cinema.token'

export const session = {
  token: (): string | null => localStorage.getItem(TOKEN_KEY),
  save(token: string | null) {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  },
}

/** An error response of the API: {"error": {"code", "message", "details"}}. */
export class ApiError extends Error {
  status: number
  code: string
  details: unknown

  constructor(status: number, code: string, message: string, details: unknown) {
    super(message)
    this.status = status
    this.code = code
    this.details = details
  }
}

type Query = Record<string, string | number | undefined | null>

type Options = {
  method?: string
  body?: unknown
  query?: Query
}

function url(path: string, query?: Query): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
  }
  const qs = params.toString()
  return `/api${path}${qs ? `?${qs}` : ''}`
}

async function send(path: string, { method = 'GET', body, query }: Options): Promise<Response> {
  const headers: Record<string, string> = {}
  const token = session.token()
  if (token) headers.Authorization = `Bearer ${token}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const res = await fetch(url(path, query), {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    const data = await res.json().catch(() => null)
    const error = data?.error ?? {}
    if (res.status === 401 && token) session.save(null) // the session expired: forget it
    throw new ApiError(res.status, error.code ?? 'error', error.message ?? res.statusText, error.details)
  }
  return res
}

/** Call the API and return the JSON body (undefined for 204). */
export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const res = await send(path, options)
  return (res.status === 204 ? undefined : await res.json()) as T
}

/** Like `api`, and also says whether the response came from the Redis cache (X-Cache header). */
export async function apiCached<T>(path: string, options: Options = {}): Promise<{ data: T; cached: boolean }> {
  const res = await send(path, options)
  return { data: (await res.json()) as T, cached: res.headers.get('X-Cache') === 'HIT' }
}

/** Download an API response as a file (the data export). */
export async function download(path: string, fallbackName: string): Promise<void> {
  const res = await send(path, {})
  const name = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')?.[1] ?? fallbackName
  const link = document.createElement('a')
  link.href = URL.createObjectURL(await res.blob())
  link.download = name
  link.click()
  URL.revokeObjectURL(link.href)
}

/** A message for the user: the API's own message for API errors. */
export function messageOf(error: unknown): string {
  if (error instanceof ApiError) return error.message
  return 'The server is not reachable. Is the backend running?'
}

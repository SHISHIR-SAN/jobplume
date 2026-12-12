// Shared types and helpers for Cloudflare Pages Functions.
// No npm dependencies: these files are bundled by Pages on deploy.

export interface Env {
  TURSO_URL?: string
  TURSO_TOKEN?: string
  ACCESS_TEAM_DOMAIN?: string
  ACCESS_AUD?: string
  OPERATOR_EMAIL?: string
  GITHUB_REPO?: string
  GITHUB_DISPATCH_TOKEN?: string
  DEV_BYPASS?: string
}

export interface Ctx {
  request: Request
  env: Env
  params: Record<string, string>
  data: Record<string, unknown>
  next: () => Promise<Response>
}

export type Handler = (ctx: Ctx) => Promise<Response> | Response

export class ApiError extends Error {
  status: number
  detail?: string

  constructor(status: number, message: string, detail?: string) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

export function json(data: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'content-type': 'application/json; charset=utf-8',
      'cache-control': 'no-store',
      ...headers,
    },
  })
}

export async function readJson<T>(request: Request): Promise<T> {
  try {
    return (await request.json()) as T
  } catch {
    throw new ApiError(400, 'invalid JSON body')
  }
}

export function requireEnv(env: Env, key: keyof Env): string {
  const value = env[key]
  if (!value) throw new ApiError(503, `${key} is not configured`)
  return String(value)
}

export function methodNotAllowed(allow: string): Response {
  return json({ error: 'method_not_allowed', detail: `use ${allow}` }, 405, { allow })
}

export function handleError(error: unknown): Response {
  if (error instanceof ApiError) {
    return json({ error: error.message, detail: error.detail ?? null }, error.status)
  }
  const message = error instanceof Error ? error.message : String(error)
  return json({ error: 'internal_error', detail: message }, 500)
}

export function clampInt(value: string | null, fallback: number, min: number, max: number): number {
  const n = Number.parseInt(value ?? '', 10)
  if (!Number.isFinite(n)) return fallback
  return Math.min(max, Math.max(min, n))
}

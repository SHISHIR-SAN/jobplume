// Minimal Turso/libSQL HTTP client using the v2 pipeline endpoint.
// No `@libsql/client` dependency, so the Pages build stays trivial.

import { ApiError, requireEnv, type Env } from './_http'

type Value = { type: string; value?: string | number | null }
type Cell = { type: string; value: string | null }
type Result = {
  type: 'ok' | 'error'
  response?: {
    type: string
    result?: {
      cols: Array<{ name: string }>
      rows: Cell[][]
      affected_row_count?: number
    }
  }
  error?: { message: string; code?: string }
}

export interface Rows {
  columns: string[]
  rows: Record<string, unknown>[]
  affected: number
}

function encode(value: unknown): Value {
  if (value === null || value === undefined) return { type: 'null' }
  if (typeof value === 'boolean') return { type: 'integer', value: value ? '1' : '0' }
  if (typeof value === 'number') {
    // v2 protocol: float values must be JSON numbers (not strings), otherwise
    // libSQL rejects the whole request with `invalid type: string, expected f64`.
    return Number.isInteger(value)
      ? { type: 'integer', value: String(value) }
      : { type: 'float', value }
  }
  return { type: 'text', value: String(value) }
}

function decode(cell: Cell): unknown {
  if (cell.type === 'null') return null
  if (cell.type === 'integer' || cell.type === 'float') return Number(cell.value)
  return cell.value
}

function endpoint(raw: string): string {
  let url = raw.trim().replace(/^libsql:\/\//, 'https://').replace(/^wss:\/\//, 'https://')
  url = url.replace(/\/+$/, '')
  if (!url.endsWith('/v2/pipeline')) url += '/v2/pipeline'
  return url
}

export async function execute(env: Env, sql: string, args: unknown[] = []): Promise<Rows> {
  const url = endpoint(requireEnv(env, 'TURSO_URL'))
  const token = requireEnv(env, 'TURSO_TOKEN')

  const response = await fetch(url, {
    method: 'POST',
    headers: {
      authorization: `Bearer ${token}`,
      'content-type': 'application/json',
    },
    body: JSON.stringify({
      requests: [
        { type: 'execute', stmt: { sql, args: args.map(encode) } },
        { type: 'close' },
      ],
    }),
    signal: AbortSignal.timeout(10_000),
  })

  const text = await response.text()
  if (!response.ok) {
    throw new ApiError(502, 'turso request failed', `${response.status}: ${text.slice(0, 300)}`)
  }

  let payload: { results?: Result[] }
  try {
    payload = JSON.parse(text)
  } catch {
    throw new ApiError(502, 'turso returned non-JSON', text.slice(0, 300))
  }

  const result = payload.results?.[0]
  if (!result || result.type === 'error') {
    throw new ApiError(502, 'turso query failed', result?.error?.message ?? 'empty response')
  }

  const body = result.response?.result
  if (!body) return { columns: [], rows: [], affected: 0 }

  const columns = body.cols.map((c) => c.name)
  const rows = body.rows.map((cells) => {
    const row: Record<string, unknown> = {}
    cells.forEach((cell, i) => { row[columns[i]] = decode(cell) })
    return row
  })
  return { columns, rows, affected: body.affected_row_count ?? 0 }
}

export async function all(env: Env, sql: string, args: unknown[] = []): Promise<Record<string, unknown>[]> {
  return (await execute(env, sql, args)).rows
}

export async function one(env: Env, sql: string, args: unknown[] = []): Promise<Record<string, unknown> | null> {
  const rows = await all(env, sql, args)
  return rows[0] ?? null
}

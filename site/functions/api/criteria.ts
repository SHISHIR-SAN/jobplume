import { ApiError, handleError, json, methodNotAllowed, readJson, type Ctx } from './_http'
import { execute, one } from './_turso'

interface Body {
  document?: Record<string, unknown>
  version?: number
}

const REQUIRED = ['functions', 'seniority', 'geo', 'pay', 'freshness', 'quality',
  'scoring', 'sources', 'delivery'] as const

function validate(doc: Record<string, unknown>): void {
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) {
    throw new ApiError(422, 'document must be an object')
  }
  const fns = doc.functions
  if (!fns) {
    throw new ApiError(422, 'functions is required')
  }
  // Accept both formats:
  // - Legacy: functions: string[]
  // - New: functions: { primary: string[], aspirational: string[] }
  if (Array.isArray(fns)) {
    if (fns.length === 0) throw new ApiError(422, 'functions must be non-empty')
  } else if (typeof fns === 'object') {
    const primary = (fns as Record<string, unknown>).primary
    const aspirational = (fns as Record<string, unknown>).aspirational
    if (!Array.isArray(primary) || primary.length === 0) {
      throw new ApiError(422, 'functions.primary must be a non-empty array')
    }
    if (aspirational !== undefined && !Array.isArray(aspirational)) {
      throw new ApiError(422, 'functions.aspirational must be an array')
    }
  } else {
    throw new ApiError(422, 'functions must be an array or {primary, aspirational}')
  }
  for (const key of REQUIRED) {
    if (!(key in doc)) throw new ApiError(422, `missing '${key}'`)
  }

  const pay = doc.pay as Record<string, unknown>
  const lanes = (pay?.lanes ?? {}) as Record<string, Record<string, unknown>>
  for (const [name, lane] of Object.entries(lanes)) {
    const min = Number(lane?.min)
    const max = Number(lane?.max)
    if (!Number.isFinite(min) || !Number.isFinite(max)) {
      throw new ApiError(422, `pay lane ${name}: min and max are required`)
    }
    if (min >= max) throw new ApiError(422, `pay lane ${name}: min must be < max`)
  }

  const score = doc.scoring as Record<string, unknown>
  const threshold = Number(score?.threshold ?? 45)
  if (!Number.isFinite(threshold) || threshold < 0 || threshold > 100) {
    throw new ApiError(422, 'scoring.threshold must be in [0, 100]')
  }

  const delivery = doc.delivery as Record<string, unknown>
  const cap = Number(delivery?.tier_a_cap ?? 20)
  if (!Number.isInteger(cap) || cap < 5 || cap > 40) {
    throw new ApiError(422, 'delivery.tier_a_cap must be in [5, 40]')
  }
}

async function current(env: Ctx['env']) {
  const row = await one(env, 'SELECT version, document, updated_at FROM criteria WHERE id = 1')
  if (!row) return null
  let document: unknown = row.document
  try {
    document = typeof row.document === 'string' ? JSON.parse(row.document) : row.document
  } catch {
    throw new ApiError(500, 'stored criteria is not valid JSON')
  }
  return { version: Number(row.version), document, updated_at: row.updated_at }
}

export const onRequestGet = async (ctx: Ctx): Promise<Response> => {
  try {
    const row = await current(ctx.env)
    if (!row) throw new ApiError(404, 'criteria not seeded')
    return json(row)
  } catch (error) {
    return handleError(error)
  }
}

export const onRequestPut = async (ctx: Ctx): Promise<Response> => {
  try {
    const body = await readJson<Body>(ctx.request)
    if (!body.document) throw new ApiError(422, 'document is required')
    validate(body.document)

    const existing = await current(ctx.env)
    if (body.version !== undefined && existing && Number(body.version) !== existing.version) {
      throw new ApiError(409, 'criteria changed elsewhere',
        `expected version ${existing.version}, got ${body.version}`)
    }

    const now = new Date().toISOString()
    const document = JSON.stringify(body.document)
    await execute(
      ctx.env,
      `INSERT INTO criteria(id, version, document, updated_at) VALUES (1, 1, ?, ?)
       ON CONFLICT(id) DO UPDATE SET
         version = criteria.version + 1,
         document = excluded.document,
         updated_at = excluded.updated_at`,
      [document, now],
    )

    const saved = await current(ctx.env)
    const identity = ctx.data.identity as { email?: string } | undefined
    await execute(
      ctx.env,
      'INSERT INTO events(ts, kind, source, detail) VALUES (?,?,?,?)',
      [now, 'criteria_saved', 'dashboard',
        JSON.stringify({ version: saved?.version, actor: identity?.email ?? 'operator' })],
    )
    return json({ ok: true, version: saved?.version, updated_at: saved?.updated_at })
  } catch (error) {
    return handleError(error)
  }
}

export const onRequest = async (ctx: Ctx): Promise<Response> => {
  if (ctx.request.method === 'GET') return onRequestGet(ctx)
  if (ctx.request.method === 'PUT') return onRequestPut(ctx)
  return methodNotAllowed('GET, PUT')
}

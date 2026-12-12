import { ApiError, clampInt, handleError, json, methodNotAllowed, type Ctx } from './_http'
import { all, one } from './_turso'

const SORTS: Record<string, string> = {
  score: 'uj.score DESC, uj.id DESC',
  recent: 'j.posted_at IS NULL, j.posted_at DESC, uj.id DESC',
  company: 'j.company COLLATE NOCASE ASC, uj.score DESC',
  pay: 'j.salary_max IS NULL, j.salary_max DESC, uj.score DESC',
}

const STATES = new Set(['QUEUED', 'DELIVERED', 'SAVED', 'APPLIED', 'SKIPPED'])
const TIERS = new Set(['A', 'B', 'C'])

function list(value: string | null): string[] {
  return (value ?? '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
}

export const onRequestGet = async (ctx: Ctx): Promise<Response> => {
  try {
    const url = new URL(ctx.request.url)
    const params = url.searchParams

    const where: string[] = ['uj.user_id = 1', "uj.state <> 'REJECTED'"]
    const args: unknown[] = []

    const state = (params.get('state') ?? 'QUEUED').toUpperCase()
    if (state !== 'ANY') {
      if (!STATES.has(state)) throw new ApiError(400, 'invalid state', state)
      where.push('uj.state = ?')
      args.push(state)
    }

    const tiers = list(params.get('tier')).map((t) => t.toUpperCase())
    if (tiers.length) {
      if (tiers.some((t) => !TIERS.has(t))) throw new ApiError(400, 'invalid tier')
      where.push(`uj.tier IN (${tiers.map(() => '?').join(',')})`)
      args.push(...tiers)
    }

    const functions = list(params.get('function'))
    if (functions.length) {
      where.push(`j.function IN (${functions.map(() => '?').join(',')})`)
      args.push(...functions)
    }

    const domains = list(params.get('domain'))
    if (domains.length) {
      where.push(`j.domain IN (${domains.map(() => '?').join(',')})`)
      args.push(...domains)
    }

    const sources = list(params.get('source'))
    if (sources.length) {
      where.push(`j.source IN (${sources.map(() => '?').join(',')})`)
      args.push(...sources)
    }

    const q = (params.get('q') ?? '').trim()
    if (q) {
      const needle = `%${q.toLowerCase()}%`
      where.push('(lower(j.title) LIKE ? OR lower(j.company) LIKE ?)')
      args.push(needle, needle)
    }

    const minScore = Number.parseFloat(params.get('min_score') ?? '')
    if (Number.isFinite(minScore)) {
      where.push('uj.score >= ?')
      args.push(minScore)
    }

    const sort = SORTS[params.get('sort') ?? 'score'] ?? SORTS.score
    const limit = clampInt(params.get('limit'), 50, 1, 200)
    const offset = clampInt(params.get('offset'), 0, 0, 100_000)
    const clause = where.join(' AND ')

    const totalRow = await one(
      ctx.env,
      `SELECT COUNT(*) AS c FROM user_jobs uj JOIN jobs j ON j.id = uj.job_id WHERE ${clause}`,
      args,
    )

    const rows = await all(
      ctx.env,
      `SELECT
         uj.id AS user_job_id, uj.job_id, uj.score, uj.tier, uj.state, uj.reason,
         uj.matched_skills, uj.missing_skills, uj.pay_verdict, uj.resume_variant,
         uj.delivered_at, uj.applied_at, uj.created_at,
         j.title, j.company, j.location, j.country_code, j.url, j.apply_url,
         j.source, j.posted_at, j.discovered_at, j.function, j.domain,
         j.seniority_band, j.salary_min, j.salary_max, j.salary_currency,
         j.salary_period, j.salary_basis, j.is_remote, j.remote_scope, j.job_quality
       FROM user_jobs uj JOIN jobs j ON j.id = uj.job_id
       WHERE ${clause}
       ORDER BY ${sort}
       LIMIT ? OFFSET ?`,
      [...args, limit, offset],
    )

    return json({
      jobs: rows,
      total: Number(totalRow?.c ?? 0),
      limit,
      offset,
      filters: { state, tiers, functions, domains, sources, q, sort: params.get('sort') ?? 'score' },
    })
  } catch (error) {
    return handleError(error)
  }
}

export const onRequest = async (ctx: Ctx): Promise<Response> =>
  ctx.request.method === 'GET' ? onRequestGet(ctx) : methodNotAllowed('GET')

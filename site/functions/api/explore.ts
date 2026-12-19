// Explore: search the whole discovered-job library, not just the Telegram
// profile. Rejected rows are included on purpose — an aspirational role that
// failed the primary gate is exactly what "Explore" is for. Nothing here
// mutates state or sends notifications.

import { ApiError, clampInt, handleError, json, methodNotAllowed, type Ctx } from './_http'
import { all, one } from './_turso'
import { parseList, resolveCountries } from './_explore_shared'

const SORTS: Record<string, string> = {
  score: 'uj.score IS NULL, uj.score DESC, j.posted_at DESC',
  recent: 'j.posted_at IS NULL, j.posted_at DESC, j.id DESC',
  company: 'j.company COLLATE NOCASE ASC, j.posted_at DESC',
  pay: 'j.salary_max IS NULL, j.salary_max DESC, j.posted_at DESC',
  title: 'j.title COLLATE NOCASE ASC',
}

const STATES = new Set(['QUEUED', 'DELIVERED', 'SAVED', 'APPLIED', 'SKIPPED', 'REJECTED'])
const TIERS = new Set(['A', 'B', 'C'])
const REMOTE_VALUES = new Set(['worldwide', 'remote', 'onsite'])

export const onRequestGet = async (ctx: Ctx): Promise<Response> => {
  try {
    const params = new URL(ctx.request.url).searchParams

    const where: string[] = ['1 = 1']
    const args: unknown[] = []

    const scope = (params.get('scope') ?? 'all').toLowerCase() === 'tracked'
      ? 'tracked'
      : 'all'
    if (scope === 'tracked') {
      where.push('uj.user_id = 1', "uj.state <> 'REJECTED'")
    }

    const state = (params.get('state') ?? 'ANY').toUpperCase()
    if (state !== 'ANY') {
      if (!STATES.has(state)) throw new ApiError(400, 'invalid state', state)
      where.push('uj.state = ?')
      args.push(state)
    }

    const tiers = parseList(params.get('tier')).map((t) => t.toUpperCase())
    if (tiers.length) {
      if (tiers.some((t) => !TIERS.has(t))) throw new ApiError(400, 'invalid tier')
      where.push(`uj.tier IN (${tiers.map(() => '?').join(',')})`)
      args.push(...tiers)
    }

    const functions = parseList(params.get('function'))
    if (functions.length) {
      where.push(`j.function IN (${functions.map(() => '?').join(',')})`)
      args.push(...functions)
    }

    const domains = parseList(params.get('domain'))
    if (domains.length) {
      where.push(`j.domain IN (${domains.map(() => '?').join(',')})`)
      args.push(...domains)
    }

    const sources = parseList(params.get('source'))
    if (sources.length) {
      where.push(`j.source IN (${sources.map(() => '?').join(',')})`)
      args.push(...sources)
    }

    // Any ISO code works, even one we have no display name for. "worldwide"
    // is a real filter: remote rows with no country pin.
    const countries = resolveCountries(parseList(params.get('country')))
    const countryClauses: string[] = []
    if (countries.codes.length) {
      countryClauses.push(`j.country_code IN (${countries.codes.map(() => '?').join(',')})`)
      args.push(...countries.codes)
    }
    if (countries.worldwide) {
      countryClauses.push("(j.country_code IS NULL OR j.country_code = '') AND (j.is_remote = 1 OR lower(j.remote_scope) = 'worldwide')")
    }
    for (const name of countries.names) {
      countryClauses.push('lower(j.location) LIKE ?')
      args.push(`%${name.toLowerCase()}%`)
    }
    if (countryClauses.length) where.push(`(${countryClauses.join(' OR ')})`)

    const location = (params.get('location') ?? '').trim()
    if (location) {
      where.push('lower(j.location) LIKE ?')
      args.push(`%${location.toLowerCase()}%`)
    }

    const remote = (params.get('remote') ?? '').toLowerCase()
    if (remote) {
      if (!REMOTE_VALUES.has(remote)) throw new ApiError(400, 'invalid remote filter', remote)
      if (remote === 'worldwide') {
        where.push("(j.is_remote = 1 OR lower(j.remote_scope) = 'worldwide') AND (j.country_code IS NULL OR j.country_code = '' OR lower(j.remote_scope) = 'worldwide')")
      } else if (remote === 'remote') {
        where.push('j.is_remote = 1')
      } else {
        where.push('j.is_remote = 0 AND lower(COALESCE(j.remote_scope, \'\')) <> \'worldwide\'')
      }
    }

    const q = (params.get('q') ?? '').trim()
    if (q) {
      const needle = `%${q.toLowerCase()}%`
      where.push('(lower(j.title) LIKE ? OR lower(j.company) LIKE ? OR lower(j.location) LIKE ?)')
      args.push(needle, needle, needle)
    }

    const minScore = Number.parseFloat(params.get('min_score') ?? '')
    if (Number.isFinite(minScore)) {
      where.push('uj.score >= ?')
      args.push(minScore)
    }

    const sortKey = params.get('sort') ?? 'score'
    const sort = SORTS[sortKey] ?? SORTS.score
    const limit = clampInt(params.get('limit'), 50, 1, 200)
    const offset = clampInt(params.get('offset'), 0, 0, 100_000)
    const clause = where.join(' AND ')

    const totalRow = await one(
      ctx.env,
      `SELECT COUNT(*) AS c
         FROM jobs j LEFT JOIN user_jobs uj
           ON uj.job_id = j.id AND uj.user_id = 1
        WHERE ${clause}`,
      args,
    )

    const rows = await all(
      ctx.env,
      `SELECT
         j.id AS job_id, j.title, j.company, j.location, j.country_code,
         j.url, j.apply_url, j.source, j.posted_at, j.discovered_at,
         j.function, j.domain, j.seniority_band, j.is_remote, j.remote_scope,
         j.salary_min, j.salary_max, j.salary_currency, j.salary_period,
         j.salary_basis, j.description,
         uj.id AS user_job_id, uj.score, uj.tier, uj.state, uj.reason,
         uj.reject_stage, uj.reject_reason, uj.matched_skills, uj.applied_at
       FROM jobs j LEFT JOIN user_jobs uj
         ON uj.job_id = j.id AND uj.user_id = 1
       WHERE ${clause}
       ORDER BY ${sort}
       LIMIT ? OFFSET ?`,
      [...args, limit, offset],
    )

    // Facets are computed on the whole library so the user can discover
    // countries/functions they never configured in their primary profile.
    const [countryRows, functionRows, domainRows, sourceRows, worldRow] = await Promise.all([
      all(ctx.env, `SELECT country_code AS code, COUNT(*) AS c FROM jobs
                    WHERE country_code IS NOT NULL AND country_code <> ''
                    GROUP BY country_code ORDER BY c DESC LIMIT 60`),
      all(ctx.env, `SELECT function, COUNT(*) AS c FROM jobs
                    WHERE function IS NOT NULL AND function <> ''
                    GROUP BY function ORDER BY c DESC LIMIT 60`),
      all(ctx.env, `SELECT domain, COUNT(*) AS c FROM jobs
                    WHERE domain IS NOT NULL AND domain <> ''
                    GROUP BY domain ORDER BY c DESC LIMIT 40`),
      all(ctx.env, `SELECT source, COUNT(*) AS c FROM jobs
                    GROUP BY source ORDER BY c DESC`),
      one(ctx.env, `SELECT COUNT(*) AS c FROM jobs
                    WHERE (country_code IS NULL OR country_code = '')
                      AND (is_remote = 1 OR lower(remote_scope) = 'worldwide')`),
    ])

    const count = (rows: Record<string, unknown>[], key: string) =>
      rows.map((r) => ({ name: String(r[key] ?? ''), count: Number(r.c ?? 0) }))

    return json({
      jobs: rows,
      total: Number(totalRow?.c ?? 0),
      limit,
      offset,
      scope,
      facets: {
        countries: [
          { name: 'worldwide', count: Number(worldRow?.c ?? 0) },
          ...count(countryRows, 'code'),
        ],
        functions: count(functionRows, 'function'),
        domains: count(domainRows, 'domain'),
        sources: count(sourceRows, 'source'),
      },
      filters: {
        q, scope, state, tiers, functions, domains, sources,
        country: countries, location, remote, sort: sortKey, minScore,
      },
    })
  } catch (error) {
    return handleError(error)
  }
}

export const onRequest = async (ctx: Ctx): Promise<Response> =>
  ctx.request.method === 'GET' ? onRequestGet(ctx) : methodNotAllowed('GET')

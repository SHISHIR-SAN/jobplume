// Track a result from Live Explore. Saved rows are marked SAVED (not scored by
// the primary profile) so they show up in Library / All jobs without ever
// entering the Telegram digest. The dedupe key is recomputed here from the
// canonical fields — clients cannot forge it.

import { ApiError, handleError, json, methodNotAllowed, readJson, type Ctx } from './_http'
import { one, execute } from './_turso'
import { dedupKey, normCompany, normTitle, parseDate } from './_explore_shared'

interface Item {
  title?: unknown
  company?: unknown
  url?: unknown
  source?: unknown
  location?: unknown
  country_code?: unknown
  is_remote?: unknown
  remote_scope?: unknown
  description?: unknown
  posted_at?: unknown
  function?: unknown
  domain?: unknown
}

interface Body {
  jobs?: Item[]
}

const INSERT_JOB = `INSERT OR IGNORE INTO jobs (
  title, company, company_norm, location, country_code, url, apply_url,
  source, source_job_id, dedup_key, description, posted_at,
  discovered_at, last_seen_at, is_remote, remote_scope, function, domain,
  status, job_quality, raw_json
) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`

export const onRequestPost = async (ctx: Ctx): Promise<Response> => {
  try {
    const body = await readJson<Body>(ctx.request)
    const items = Array.isArray(body.jobs) ? body.jobs.slice(0, 20) : []
    if (!items.length) throw new ApiError(422, 'jobs must be a non-empty array')

    const now = new Date().toISOString()
    let saved = 0
    let duplicates = 0

    for (const item of items) {
      const title = String(item.title ?? '').trim()
      const company = String(item.company ?? '').trim()
      const url = String(item.url ?? '').trim()
      const source = String(item.source ?? 'explore').trim() || 'explore'
      if (!title || !company || !/^https?:\/\//i.test(url)) {
        duplicates += 1
        continue
      }
      const location = String(item.location ?? '').trim()
      const key = await dedupKey(title, company, location)
      const before = await one(ctx.env, 'SELECT id FROM jobs WHERE dedup_key = ?', [key])
      if (before) {
        duplicates += 1
        continue
      }

      await execute(ctx.env, INSERT_JOB, [
        title,
        company,
        normCompany(company),
        location || null,
        String(item.country_code ?? '').trim().toUpperCase() || null,
        url,
        url,
        source.slice(0, 40),
        `explore:${key}`,
        key,
        String(item.description ?? '').slice(0, 20000),
        parseDate(item.posted_at ?? item.postedAt),
        now,
        now,
        item.is_remote ? 1 : 0,
        String(item.remote_scope ?? 'unknown').slice(0, 20),
        String(item.function ?? '').trim() || null,
        String(item.domain ?? '').trim() || null,
        'OPEN',
        100,
        JSON.stringify({ origin: 'live-explore', norm_title: normTitle(title) }),
      ])

      const row = await one(ctx.env, 'SELECT id FROM jobs WHERE dedup_key = ?', [key])
      if (!row) {
        duplicates += 1
        continue
      }
      await execute(ctx.env,
        `INSERT OR IGNORE INTO user_jobs
           (user_id, job_id, score, reason, state, pay_verdict, resume_variant, created_at)
         VALUES (1, ?, 0, ?, 'SAVED', 'unknown', 'base', ?)`,
        [Number(row.id), 'explore: saved for review — not scored by the primary profile', now],
      )
      saved += 1
    }

    // Track is a user action; log it like the other dashboard actions.
    await execute(ctx.env,
      'INSERT INTO events(ts, kind, source, detail) VALUES (?,?,?,?)',
      [now, 'track', 'explore', JSON.stringify({ saved, duplicates })],
    )

    return json({ ok: true, saved, duplicates })
  } catch (error) {
    return handleError(error)
  }
}

export const onRequest = async (ctx: Ctx): Promise<Response> =>
  ctx.request.method === 'POST' ? onRequestPost(ctx) : methodNotAllowed('POST')

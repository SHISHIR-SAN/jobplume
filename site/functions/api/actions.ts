import { ApiError, handleError, json, methodNotAllowed, readJson, type Ctx } from './_http'
import { execute, one } from './_turso'

const STATES = new Set(['QUEUED', 'DELIVERED', 'SAVED', 'APPLIED', 'SKIPPED'])

interface Body {
  job_id?: number
  state?: string
}

export const onRequestPost = async (ctx: Ctx): Promise<Response> => {
  try {
    const body = await readJson<Body>(ctx.request)
    const id = Number(body.job_id)
    const state = String(body.state ?? '').toUpperCase()

    if (!Number.isInteger(id) || id <= 0) throw new ApiError(400, 'job_id must be a positive integer')
    if (!STATES.has(state)) throw new ApiError(400, 'invalid state', state)

    const now = new Date().toISOString()
    const result = await execute(
      ctx.env,
      `UPDATE user_jobs
          SET state = ?,
              applied_at = CASE WHEN ? = 'APPLIED' THEN ? ELSE applied_at END
        WHERE id = ? AND user_id = 1`,
      [state, state, now, id],
    )
    if (!result.affected) throw new ApiError(404, 'job not found', String(id))

    const identity = ctx.data.identity as { email?: string } | undefined
    await execute(
      ctx.env,
      'INSERT INTO events(ts, kind, source, job_id, detail) VALUES (?,?,?,?,?)',
      [now, 'action', 'dashboard', id,
        JSON.stringify({ state, actor: identity?.email ?? 'operator' })],
    )

    const row = await one(ctx.env,
      'SELECT id, state, applied_at, delivered_at FROM user_jobs WHERE id = ? AND user_id = 1',
      [id])
    return json({ ok: true, job: row })
  } catch (error) {
    return handleError(error)
  }
}

export const onRequest = async (ctx: Ctx): Promise<Response> =>
  ctx.request.method === 'POST' ? onRequestPost(ctx) : methodNotAllowed('POST')

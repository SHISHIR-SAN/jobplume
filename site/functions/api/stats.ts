import { handleError, json, methodNotAllowed, type Ctx } from './_http'
import { all, one } from './_turso'

const ACTIVE = "('QUEUED','DELIVERED','SAVED','APPLIED','SKIPPED')"

export const onRequestGet = async (ctx: Ctx): Promise<Response> => {
  try {
    const rows = await all(
      ctx.env,
      `SELECT state, tier, COUNT(*) AS c FROM user_jobs
       WHERE user_id = 1 AND state IN ${ACTIVE}
       GROUP BY state, tier`,
    )

    const byState: Record<string, number> = {}
    const byTier: Record<string, number> = { A: 0, B: 0, C: 0 }
    for (const row of rows) {
      const state = String(row.state)
      byState[state] = (byState[state] ?? 0) + Number(row.c)
      if (state === 'QUEUED' && row.tier) byTier[String(row.tier)] = Number(row.c)
    }

    const bySource = await all(
      ctx.env,
      `SELECT j.source AS source, COUNT(*) AS c
       FROM user_jobs uj JOIN jobs j ON j.id = uj.job_id
       WHERE uj.user_id = 1 AND uj.state IN ${ACTIVE}
       GROUP BY j.source ORDER BY c DESC`,
    )
    const byFunction = await all(
      ctx.env,
      `SELECT j.function AS function, COUNT(*) AS c
       FROM user_jobs uj JOIN jobs j ON j.id = uj.job_id
       WHERE uj.user_id = 1 AND uj.state IN ${ACTIVE}
       GROUP BY j.function ORDER BY c DESC`,
    )

    const queued = await one(ctx.env,
      "SELECT COUNT(*) AS c FROM user_jobs WHERE user_id = 1 AND state = 'QUEUED'")
    const delivered = await one(ctx.env,
      "SELECT COUNT(*) AS c FROM user_jobs WHERE user_id = 1 AND state = 'DELIVERED'")
    const applied = await one(ctx.env,
      "SELECT COUNT(*) AS c FROM user_jobs WHERE user_id = 1 AND state = 'APPLIED'")

    return json({
      counts: {
        strong: byTier.A ?? 0,
        tier_a: byTier.A ?? 0,
        tier_b: byTier.B ?? 0,
        tier_c: byTier.C ?? 0,
        total: Object.values(byState).reduce((a, b) => a + b, 0),
        queued: byState.QUEUED ?? 0,
        delivered: byState.DELIVERED ?? 0,
        applied: byState.APPLIED ?? 0,
        saved: byState.SAVED ?? 0,
        skipped: byState.SKIPPED ?? 0,
      },
      stats: {
        by_source: bySource.map((r) => ({ source: r.source ?? 'unknown', count: Number(r.c) })),
        by_function: byFunction.map((r) => ({ function: r.function ?? 'unparsed', count: Number(r.c) })),
        funnel: [
          { stage: 'queued', count: Number(queued?.c ?? 0) },
          { stage: 'delivered', count: Number(delivered?.c ?? 0) },
          { stage: 'applied', count: Number(applied?.c ?? 0) },
        ],
      },
    })
  } catch (error) {
    return handleError(error)
  }
}

export const onRequest = async (ctx: Ctx): Promise<Response> =>
  ctx.request.method === 'GET' ? onRequestGet(ctx) : methodNotAllowed('GET')

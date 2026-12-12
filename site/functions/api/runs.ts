import { clampInt, handleError, json, methodNotAllowed, type Ctx } from './_http'
import { all } from './_turso'

function parse(value: unknown): unknown {
  if (typeof value !== 'string') return value
  try {
    return JSON.parse(value)
  } catch {
    return value
  }
}

export const onRequestGet = async (ctx: Ctx): Promise<Response> => {
  try {
    const url = new URL(ctx.request.url)
    const limit = clampInt(url.searchParams.get('limit'), 20, 1, 100)

    const runs = await all(ctx.env,
      'SELECT * FROM run_records ORDER BY id DESC LIMIT ?', [limit])
    const sources = await all(ctx.env,
      'SELECT * FROM source_health ORDER BY source ASC')

    return json({
      runs: runs.map((run) => ({
        ...run,
        counters_json: parse(run.counters_json),
        errors_json: parse(run.errors_json),
      })),
      sources,
    })
  } catch (error) {
    return handleError(error)
  }
}

export const onRequest = async (ctx: Ctx): Promise<Response> =>
  ctx.request.method === 'GET' ? onRequestGet(ctx) : methodNotAllowed('GET')

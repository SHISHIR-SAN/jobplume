// Every /api/* request must carry a valid Cloudflare Access JWT.
// Static assets (/app, /app.js) stay public; they contain no data.

import { verifyAccess } from './_auth'
import { handleError, json, type Ctx } from './_http'

export const onRequest = async (ctx: Ctx): Promise<Response> => {
  try {
    const identity = await verifyAccess(ctx.request, ctx.env)
    if (!identity) return json({ error: 'unauthorized' }, 401)
    ctx.data.identity = identity
    return await ctx.next()
  } catch (error) {
    return handleError(error)
  }
}

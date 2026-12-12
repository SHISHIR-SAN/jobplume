import { ApiError, handleError, json, methodNotAllowed, requireEnv, type Ctx } from './_http'

interface Identity {
  email?: string
}

export const onRequestPost = async (ctx: Ctx): Promise<Response> => {
  try {
    const identity = ctx.data.identity as Identity | undefined
    if (ctx.env.OPERATOR_EMAIL &&
        (identity?.email ?? '').toLowerCase() !== ctx.env.OPERATOR_EMAIL.toLowerCase()) {
      throw new ApiError(403, 'operator only')
    }

    const repo = requireEnv(ctx.env, 'GITHUB_REPO')
    const token = requireEnv(ctx.env, 'GITHUB_DISPATCH_TOKEN')
    if (!/^[\w.-]+\/[\w.-]+$/.test(repo)) throw new ApiError(503, 'GITHUB_REPO must be owner/name')

    const response = await fetch(
      `https://api.github.com/repos/${repo}/actions/workflows/scan.yml/dispatches`,
      {
        method: 'POST',
        headers: {
          authorization: `Bearer ${token}`,
          accept: 'application/vnd.github+json',
          'x-github-api-version': '2022-11-28',
          'user-agent': 'jobplume-dashboard',
          'content-type': 'application/json',
        },
        body: JSON.stringify({ ref: 'main' }),
        signal: AbortSignal.timeout(10_000),
      },
    )

    if (response.status !== 204) {
      const detail = (await response.text()).slice(0, 300)
      throw new ApiError(502, 'github dispatch failed', `${response.status}: ${detail}`)
    }
    return json({ dispatched: true, workflow: 'scan.yml', ref: 'main' }, 202)
  } catch (error) {
    return handleError(error)
  }
}

export const onRequest = async (ctx: Ctx): Promise<Response> =>
  ctx.request.method === 'POST' ? onRequestPost(ctx) : methodNotAllowed('POST')

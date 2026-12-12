// Cloudflare Access JWT verification.
//
// The dashboard is deployed behind Access, but the Pages project is also
// reachable at *.pages.dev where Access does not apply. Requiring the presence
// of a header would therefore be spoofable, so we verify the RS256 signature
// against the team's JWKS and check issuer + audience before trusting it.

import { ApiError, type Env } from './_http'

interface Identity {
  email: string
  sub: string
}

interface Jwk extends JsonWebKey {
  kid?: string
}

let cache: { url: string; expires: number; keys: Jwk[] } | null = null

function b64urlBytes(value: string): Uint8Array {
  let s = value.replace(/-/g, '+').replace(/_/g, '/')
  while (s.length % 4) s += '='
  const binary = atob(s)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
  return bytes
}

function b64urlJson<T>(value: string): T {
  return JSON.parse(new TextDecoder().decode(b64urlBytes(value))) as T
}

function teamDomain(raw: string): string {
  return raw.trim().replace(/^https?:\/\//, '').replace(/\/+$/, '')
}

async function keysFor(team: string): Promise<Jwk[]> {
  const url = `https://${team}/cdn-cgi/access/certs`
  if (cache && cache.url === url && cache.expires > Date.now()) return cache.keys
  const response = await fetch(url, { signal: AbortSignal.timeout(8_000) })
  if (!response.ok) throw new ApiError(503, 'access JWKS unavailable', String(response.status))
  const payload = (await response.json()) as { keys?: Jwk[] }
  const keys = payload.keys ?? []
  cache = { url, expires: Date.now() + 60 * 60 * 1000, keys }
  return keys
}

function tokenFrom(request: Request): string | null {
  const header = request.headers.get('cf-access-jwt-assertion')
  if (header) return header.trim()
  const cookie = request.headers.get('cookie') ?? ''
  for (const part of cookie.split(';')) {
    const [name, ...rest] = part.trim().split('=')
    if (name === 'CF_Authorization') return rest.join('=') || null
  }
  return null
}

export async function verifyAccess(request: Request, env: Env): Promise<Identity | null> {
  if (env.DEV_BYPASS === '1') {
    return { email: 'dev@localhost', sub: 'dev' }
  }
  if (!env.ACCESS_TEAM_DOMAIN || !env.ACCESS_AUD) {
    throw new ApiError(503, 'access is not configured',
      'set ACCESS_TEAM_DOMAIN and ACCESS_AUD on the Pages project')
  }

  const token = tokenFrom(request)
  if (!token) return null

  const parts = token.split('.')
  if (parts.length !== 3) return null
  const [rawHeader, rawPayload, rawSignature] = parts

  let header: { alg?: string; kid?: string }
  let payload: { aud?: string | string[]; exp?: number; iss?: string; email?: string; sub?: string }
  try {
    header = b64urlJson(rawHeader)
    payload = b64urlJson(rawPayload)
  } catch {
    return null
  }

  if (header.alg !== 'RS256' || !header.kid) return null

  const team = teamDomain(env.ACCESS_TEAM_DOMAIN)
  const expectedIssuer = `https://${team}`
  if (payload.iss !== expectedIssuer) return null
  if (!payload.exp || payload.exp * 1000 <= Date.now()) return null

  const audiences = Array.isArray(payload.aud) ? payload.aud : [payload.aud]
  if (!audiences.includes(env.ACCESS_AUD)) return null

  const keys = await keysFor(team)
  const jwk = keys.find((key) => key.kid === header.kid)
  if (!jwk) return null

  try {
    const key = await crypto.subtle.importKey(
      'jwk',
      jwk,
      { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' },
      false,
      ['verify'],
    )
    const valid = await crypto.subtle.verify(
      'RSASSA-PKCS1-v1_5',
      key,
      b64urlBytes(rawSignature),
      new TextEncoder().encode(`${rawHeader}.${rawPayload}`),
    )
    if (!valid) return null
  } catch {
    return null
  }

  return {
    email: String(payload.email ?? ''),
    sub: String(payload.sub ?? ''),
  }
}

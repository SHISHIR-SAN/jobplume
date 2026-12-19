// Live Explore: fan out to keyless public job APIs from the Worker (no browser
// CORS problem), normalise them into one shape, apply the same conservative geo
// rules as the pipeline, and mark anything already in the library. This is
// read-only; use /api/track to save a result.

import { ApiError, clampInt, handleError, json, methodNotAllowed, readJson, type Ctx } from './_http'
import { all } from './_turso'
import {
  COUNTRY_NAMES, SEARCH_PHRASES, dedupKey, functionFromTitle, guessGeo,
  parseList, resolveCountries, searchTerms, stripHtml,
} from './_explore_shared'

const LIVE_SOURCES = [
  'workable', 'foundit', 'remotive', 'himalayas', 'jobicy', 'remoteok',
] as const

interface Body {
  q?: string
  function?: string[]
  country?: string[]
  location?: string
  remote?: string
  sources?: string[]
  limit?: number
}

interface RawJob {
  title: string
  company: string
  url: string
  source: string
  location?: string | null
  countryCode?: string | null
  description?: string | null
  postedAt?: unknown
  salaryMin?: number | null
  salaryMax?: number | null
  salaryCurrency?: string | null
  salaryPeriod?: string | null
}

export interface LiveJob extends RawJob {
  dedup_key: string
  country_code: string | null
  is_remote: boolean
  remote_scope: string
  function: string | null
  tracked: boolean
}

async function getJson(url: string, headers: Record<string, string> = {}): Promise<any> {
  const response = await fetch(url, {
    headers: { accept: 'application/json', ...headers },
    signal: AbortSignal.timeout(12_000),
  })
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return await response.json()
}

function number(value: unknown): number | null {
  const n = Number(value)
  return Number.isFinite(n) && n > 0 ? n : null
}

function firstString(...values: unknown[]): string {
  for (const value of values) {
    const text = String(value ?? '').trim()
    if (text) return text
  }
  return ''
}

function jobUrl(base: string, path: string): string {
  if (/^https?:\/\//i.test(path)) return path
  return path ? `${base}${path.startsWith('/') ? '' : '/'}${path}` : ''
}

// ---------------------------------------------------------------- adapters
async function fromWorkable(terms: string[], countries: string[],
                            locations: string[]): Promise<RawJob[]> {
  const out: RawJob[] = []
  const targets = [...countries.map((c) => COUNTRY_NAMES[c] ?? c), ...locations]
  const places = targets.length ? [...new Set(targets)].slice(0, 5) : ['']
  for (const place of places) {
    for (const term of terms.slice(0, 3)) {
      const params = new URLSearchParams({ query: term, limit: '20' })
      if (place) params.set('location', place)
      const data = await getJson(`https://jobs.workable.com/api/v1/jobs?${params}`)
      for (const raw of (data?.jobs ?? [])) {
        const loc = (raw?.location ?? {}) as Record<string, unknown>
        const locs = Array.isArray(raw?.locations) ? raw.locations as string[] : []
        const countryName = firstString(loc.countryName)
        out.push({
          title: firstString(raw?.title),
          company: firstString((raw?.company as Record<string, unknown> | undefined)?.title),
          url: firstString(raw?.url),
          source: 'workable',
          location: firstString(locs[0],
            [loc.city, loc.subregion, countryName].filter(Boolean).join(', ')),
          countryCode: null,
          description: stripHtml([raw?.description, raw?.requirementsSection,
            raw?.benefitsSection].map((v) => stripHtml(String(v ?? ''))).join(' ')),
          postedAt: raw?.created ?? raw?.updated,
          salaryMin: number((raw?.salary as Record<string, unknown> | undefined)?.min),
          salaryMax: number((raw?.salary as Record<string, unknown> | undefined)?.max),
          salaryCurrency: firstString((raw?.salary as Record<string, unknown> | undefined)?.currency),
          salaryPeriod: firstString((raw?.salary as Record<string, unknown> | undefined)?.period),
        })
      }
    }
  }
  return out
}

async function fromFoundit(terms: string[]): Promise<RawJob[]> {
  const out: RawJob[] = []
  const headers = {
    'user-agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36',
    'x-requested-with': 'XMLHttpRequest',
    referer: 'https://www.foundit.in/search/jobs',
  }
  for (const term of terms.slice(0, 3)) {
    const params = new URLSearchParams({ query: term, location: 'India', limit: '20', offset: '0' })
    const data = await getJson(`https://www.foundit.in/middleware/jobsearch?${params}`, headers)
    const response = (data?.jobSearchResponse ?? {}) as Record<string, unknown>
    for (const raw of (Array.isArray(response.data) ? response.data : [])) {
      const item = raw as Record<string, unknown>
      out.push({
        title: firstString(item.title),
        company: firstString(item.companyName, item.recruiterName),
        url: jobUrl('https://www.foundit.in', firstString(item.applyUrl, item.jdUrl, item.redirectUrl)),
        source: 'foundit',
        location: firstString(item.locations, 'India'),
        countryCode: 'IN',
        description: stripHtml([
          String(item.skills ?? ''), String(item.functions ?? ''),
          String(item.exp ?? ''),
        ].join(' ')),
        postedAt: item.createdAt,
        salaryMin: number((item.minimumSalary as Record<string, unknown> | undefined)?.absoluteValue),
        salaryMax: number((item.maximumSalary as Record<string, unknown> | undefined)?.absoluteValue),
        salaryCurrency: 'INR',
        salaryPeriod: 'year',
      })
    }
  }
  return out
}

async function fromRemotive(): Promise<RawJob[]> {
  const data = await getJson('https://remotive.com/api/remote-jobs?limit=100')
  return (data?.jobs ?? []).map((raw: Record<string, unknown>) => ({
    title: firstString(raw.title),
    company: firstString(raw.company_name),
    url: firstString(raw.url),
    source: 'remotive',
    location: firstString(raw.candidate_required_location),
    description: stripHtml(String(raw.description ?? '')),
    postedAt: raw.publication_date,
    salaryCurrency: 'USD',
  }))
}

async function fromHimalayas(): Promise<RawJob[]> {
  const data = await getJson('https://himalayas.app/jobs/api?limit=100')
  return (data?.jobs ?? []).map((raw: Record<string, unknown>) => {
    const restrictions = Array.isArray(raw.locationRestrictions)
      ? (raw.locationRestrictions as unknown[]).map(String) : []
    return {
      title: firstString(raw.title),
      company: firstString(raw.companyName),
      url: firstString(raw.applicationLink, raw.guid),
      source: 'himalayas',
      location: restrictions.join(', ') || 'Worldwide',
      description: stripHtml(String(raw.description ?? '')),
      postedAt: raw.pubDate,
      salaryMin: number(raw.minSalary),
      salaryMax: number(raw.maxSalary),
      salaryCurrency: firstString(raw.currency),
      salaryPeriod: firstString(raw.salaryPeriod),
    }
  })
}

async function fromJobicy(): Promise<RawJob[]> {
  const data = await getJson('https://jobicy.com/api/v2/remote-jobs?count=100')
  return (data?.jobs ?? []).map((raw: Record<string, unknown>) => ({
    title: firstString(raw.jobTitle),
    company: firstString(raw.companyName),
    url: firstString(raw.url),
    source: 'jobicy',
    location: firstString(raw.jobGeo, 'Worldwide'),
    description: stripHtml(firstString(raw.jobDescription, raw.jobExcerpt)),
    postedAt: raw.pubDate,
    salaryCurrency: 'USD',
  }))
}

async function fromRemoteOK(): Promise<RawJob[]> {
  const data = await getJson('https://remoteok.com/api')
  const rows = Array.isArray(data) ? data.slice(1) : []
  return rows.filter((r) => r && typeof r === 'object').map((raw: Record<string, unknown>) => ({
    title: firstString(raw.position),
    company: firstString(raw.company),
    url: firstString(raw.apply_url, raw.url),
    source: 'remoteok',
    location: firstString(raw.location, 'Worldwide'),
    description: stripHtml(String(raw.description ?? '')),
    postedAt: raw.date,
    salaryMin: number(raw.salary_min),
    salaryMax: number(raw.salary_max),
    salaryCurrency: 'USD',
    salaryPeriod: 'year',
  }))
}

export const onRequestPost = async (ctx: Ctx): Promise<Response> => {
  try {
    const body = await readJson<Body>(ctx.request)
    const q = String(body.q ?? '').trim().slice(0, 120)
    const functions = parseList(body.function).filter((f) => f in SEARCH_PHRASES).slice(0, 30)
    const countries = resolveCountries(parseList(body.country))
    const location = String(body.location ?? '').trim().slice(0, 120)
    const remote = String(body.remote ?? '').toLowerCase()
    const sources = parseList(body.sources).filter((s) =>
      (LIVE_SOURCES as readonly string[]).includes(s)).slice(0, LIVE_SOURCES.length)
    const limit = clampInt(String(body.limit ?? 40), 40, 1, 100)

    if (remote && !['worldwide', 'remote', 'onsite'].includes(remote)) {
      throw new ApiError(400, 'invalid remote filter', remote)
    }
    if (!q && !functions.length) {
      throw new ApiError(422, 'enter keywords or select at least one function')
    }

    const terms = searchTerms(functions, q)
    const selected = sources.length ? sources : [...LIVE_SOURCES]
    const wantIndia = countries.codes.includes('IN') || !countries.codes.length
    const wantRemote = !countries.codes.length || countries.worldwide || remote === 'worldwide'

    const jobs: LiveJob[] = []
    const errors: Array<{ source: string; detail: string }> = []
    const tasks: Array<[string, () => Promise<RawJob[]>]> = []
    if (selected.includes('workable')) {
      tasks.push(['workable', () => fromWorkable(terms, countries.codes,
        [...countries.names, location].filter(Boolean))])
    }
    if (selected.includes('foundit') && wantIndia) {
      tasks.push(['foundit', () => fromFoundit(terms)])
    }
    if (selected.includes('remotive') && wantRemote) {
      tasks.push(['remotive', fromRemotive])
    }
    if (selected.includes('himalayas') && wantRemote) {
      tasks.push(['himalayas', fromHimalayas])
    }
    if (selected.includes('jobicy') && wantRemote) {
      tasks.push(['jobicy', fromJobicy])
    }
    if (selected.includes('remoteok') && wantRemote) {
      tasks.push(['remoteok', fromRemoteOK])
    }

    const settled = await Promise.allSettled(tasks.map(([, run]) => run()))
    settled.forEach((result, i) => {
      const name = tasks[i][0]
      if (result.status === 'fulfilled') {
        jobs.push(...result.value)
      } else {
        errors.push({ source: name, detail: String(result.reason?.message ?? result.reason).slice(0, 200) })
      }
    })

    // Normalise, then apply the same geo/keyword rules as the stored search.
    const normalised: LiveJob[] = []
    for (const raw of jobs) {
      if (!raw.title || !raw.company || !raw.url) continue
      const geo = guessGeo(raw.location, raw.countryCode)
      const haystack = `${raw.title} ${raw.company}`.toLowerCase()
      if (q && !haystack.includes(q.toLowerCase())) continue
      if (countries.codes.length && !countries.codes.includes(geo.countryCode ?? '')) {
        const matched = countries.names.some((n) =>
          String(raw.location ?? '').toLowerCase().includes(n.toLowerCase()))
        if (!matched) continue
      }
      if (countries.worldwide && geo.countryCode && geo.scope !== 'worldwide') continue
      if (remote === 'worldwide' && geo.countryCode && geo.scope !== 'worldwide') continue
      if (remote === 'worldwide' && !geo.isRemote && geo.scope !== 'worldwide') continue
      if (remote === 'remote' && !geo.isRemote) continue
      if (remote === 'onsite' && geo.isRemote) continue
      normalised.push({
        ...raw,
        country_code: geo.countryCode,
        is_remote: geo.isRemote,
        remote_scope: geo.scope,
        function: functionFromTitle(raw.title, functions),
        dedup_key: await dedupKey(raw.title, raw.company, raw.location),
        tracked: false,
      })
    }

    // Drop in-response duplicates, then flag anything already in the library.
    const seen = new Set<string>()
    const unique: LiveJob[] = []
    for (const job of normalised) {
      if (seen.has(job.dedup_key)) continue
      seen.add(job.dedup_key)
      unique.push(job)
    }

    try {
      const keys = unique.map((j) => j.dedup_key)
      const existing = new Set<string>()
      for (let i = 0; i < keys.length; i += 50) {
        const chunk = keys.slice(i, i + 50)
        const rows = await all(ctx.env,
          `SELECT dedup_key FROM jobs WHERE dedup_key IN (${chunk.map(() => '?').join(',')})`,
          chunk)
        rows.forEach((r) => existing.add(String(r.dedup_key)))
      }
      unique.forEach((j) => { j.tracked = existing.has(j.dedup_key) })
    } catch {
      // Live results are still useful if the library lookup fails.
    }

    unique.sort((a, b) => String(b.postedAt ?? '').localeCompare(String(a.postedAt ?? '')))
    return json({
      jobs: unique.slice(0, limit),
      meta: {
        fetched: jobs.length,
        scanned: settled.length,
        errors,
        terms,
        sources: selected,
      },
    })
  } catch (error) {
    return handleError(error)
  }
}

export const onRequest = async (ctx: Ctx): Promise<Response> =>
  ctx.request.method === 'POST' ? onRequestPost(ctx) : methodNotAllowed('POST')

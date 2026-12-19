// Offline tests for the Explore APIs. esbuild resolves the extensionless
// imports the same way Pages Functions does, then we exercise the bundled
// handlers with mocked fetch (Turso + public job APIs). No network, no creds.

import { after, before, test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const apiDir = path.resolve(fileURLToPath(new URL('../functions/api/', import.meta.url)))
const work = await mkdtemp(path.join(tmpdir(), 'jobplume-explore-'))
const handlers = {}
const shared = {}

before(async () => {
  for (const name of ['explore', 'live', 'track', '_explore_shared']) {
    const outfile = path.join(work, `${name}.mjs`)
    await build({
      entryPoints: [path.join(apiDir, `${name}.ts`)],
      outfile,
      bundle: true,
      format: 'esm',
      platform: 'node',
      target: 'node24',
      logLevel: 'silent',
    })
    const mod = await import(pathToFileURL(outfile).href)
    if (name === '_explore_shared') Object.assign(shared, mod)
    else handlers[name] = mod
  }
})

after(async () => {
  await rm(work, { recursive: true, force: true })
})

function response(payload) {
  return new Response(JSON.stringify(payload), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  })
}

function turso(cols, rows, affected = 0) {
  return response({
    results: [{
      type: 'ok',
      response: {
        result: {
          cols: cols.map((name) => ({ name })),
          rows: rows.map((row) => row.map((value) => {
            if (value === null || value === undefined) return { type: 'null' }
            if (typeof value === 'number') return { type: 'integer', value: String(value) }
            return { type: 'text', value: String(value) }
          })),
          affected_row_count: affected,
        },
      },
    }],
  })
}

const sqlSeen = []
const argSeen = []
let trackedKey = ''
let trackSelectCount = 0
const originalFetch = globalThis.fetch

before(async () => {
  globalThis.fetch = async (url, options = {}) => {
    const target = String(url)
    if (target.includes('/v2/pipeline')) {
      const body = JSON.parse(String(options.body ?? '{}'))
      const stmt = (body.requests ?? []).find((r) => r.type === 'execute')?.stmt ?? {}
      const sql = String(stmt.sql ?? '')
      sqlSeen.push(sql)
      argSeen.push((stmt.args ?? []).map((a) => a?.value ?? a))
      if (sql.includes('LEFT JOIN') && sql.includes('SELECT COUNT(*)')) return turso(['c'], [[3]])
      if (sql.includes('uj.score IS NULL')) {
        return turso(['job_id', 'title', 'score', 'tier', 'state'],
          [[12, 'AI Trainer', 55, 'A', 'REJECTED']])
      }
      if (sql.includes('SELECT dedup_key FROM jobs WHERE dedup_key IN')) {
        return turso(['dedup_key'], [[trackedKey]])
      }
      if (sql.includes('SELECT id FROM jobs WHERE dedup_key = ?')) {
        // First lookup is the duplicate check (empty); second is after INSERT.
        return trackSelectCount++ % 2 === 0
          ? turso(['id'], [])
          : turso(['id'], [[42]])
      }
      return turso([], [])
    }
    if (target.includes('jobs.workable.com')) {
      return response({ jobs: [{
        title: 'Senior Data Annotator',
        company: { title: 'Acme Labs' },
        url: 'https://jobs.workable.com/view/1',
        location: { city: 'Austin', countryName: 'United States' },
        locations: ['Austin, United States'],
        description: 'Annotate data.',
        created: '2026-12-18T10:00:00Z',
      }] })
    }
    if (target.includes('remotive.com')) {
      return response({ jobs: [{
        title: 'Customer Success Manager',
        company_name: 'Globex',
        url: 'https://remotive.com/jobs/2',
        candidate_required_location: 'Anywhere',
        description: 'Work from anywhere.',
        publication_date: '2026-12-19T10:00:00Z',
      }] })
    }
    return response({ jobs: [], data: [] })
  }
})

after(() => { globalThis.fetch = originalFetch })

const env = { TURSO_URL: 'https://example.libsql.net', TURSO_TOKEN: 'test' }
const ctx = (request) => ({ request, env, params: {}, data: {}, next: async () => response({}) })

test('shared: dedupe key matches the Python pipeline', async () => {
  assert.equal(await shared.dedupKey('AI Trainer', 'Scale AI', 'Worldwide'),
    '74fd685af98a6552')
})

test('shared: country resolution and geo guessing', () => {
  const resolved = shared.resolveCountries(['India', 'DE', 'Worldwide', 'Atlantis'])
  assert.deepEqual(resolved.codes, ['IN', 'DE'])
  assert.equal(resolved.worldwide, true)
  assert.deepEqual(resolved.names, ['Atlantis'])
  assert.deepEqual(shared.guessGeo('Anywhere'), {
    countryCode: null, isRemote: true, scope: 'worldwide',
  })
  assert.equal(shared.guessGeo('Austin, United States').countryCode, 'US')
})

test('explore: library includes rejected rows, tracked scope excludes them', async () => {
  sqlSeen.length = 0
  const all = await handlers.explore.onRequestGet(ctx(
    new Request('https://jobplume.com/api/explore?scope=all&country=worldwide,IN&function=qa_quality,operations')))
  assert.equal(all.status, 200)
  const body = await all.json()
  assert.equal(body.total, 3)
  assert.equal(body.jobs[0].state, 'REJECTED')
  const joined = sqlSeen.join('\n')
  assert.ok(joined.includes("uj.state <> 'REJECTED'") === false, 'scope=all must keep rejected rows')
  assert.ok(joined.includes('j.country_code IN (?)'), 'country filter must pin IN')
  assert.ok(joined.includes("lower(j.remote_scope) = 'worldwide'"))
  assert.ok(joined.includes('j.function IN (?,?)'))

  sqlSeen.length = 0
  await handlers.explore.onRequestGet(ctx(
    new Request('https://jobplume.com/api/explore?scope=tracked&remote=worldwide')))
  const tracked = sqlSeen.join('\n')
  assert.ok(tracked.includes("uj.state <> 'REJECTED'"))
  assert.ok(tracked.includes('j.is_remote = 1'))
})

test('live: worldwide remote keeps global roles and drops country-pinned ones', async () => {
  trackedKey = await shared.dedupKey('Customer Success Manager', 'Globex', 'Anywhere')
  const result = await handlers.live.onRequestPost(ctx(new Request(
    'https://jobplume.com/api/live', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ q: 'customer success', remote: 'worldwide', limit: 20 }),
    })))
  assert.equal(result.status, 200)
  const body = await result.json()
  assert.equal(body.jobs.length, 1)
  assert.equal(body.jobs[0].source, 'remotive')
  assert.equal(body.jobs[0].remote_scope, 'worldwide')
  assert.equal(body.jobs[0].tracked, true)
  assert.deepEqual(body.meta.errors, [])
})

test('track: recomputes the dedupe key and saves as SAVED, never queued', async () => {
  sqlSeen.length = 0
  argSeen.length = 0
  trackSelectCount = 0
  const job = {
    title: 'Backend Engineer', company: 'Initech', url: 'https://example.com/j/9',
    source: 'workable', location: 'Berlin, Germany', country_code: 'DE',
    is_remote: false, remote_scope: 'country',
  }
  const result = await handlers.track.onRequestPost(ctx(new Request(
    'https://jobplume.com/api/track', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ jobs: [job] }),
    })))
  assert.equal(result.status, 200)
  assert.equal((await result.json()).saved, 1)
  const joined = sqlSeen.join('\n')
  assert.ok(joined.includes('INSERT OR IGNORE INTO jobs'))
  assert.ok(joined.includes("'SAVED'"))
  assert.ok(!joined.includes("'QUEUED'"))
  const key = await shared.dedupKey(job.title, job.company, job.location)
  assert.ok(argSeen.some((args) => args.includes(key)),
    'track must recompute the canonical dedupe key')
})

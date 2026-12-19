// Shared helpers for Explore: query parsing, country resolution, function
// phrases, and the same dedupe key the Python pipeline uses. Keeping this in
// one place stops the live search and the stored-library search drifting.

export const COUNTRY_CODES: Record<string, string> = {
  india: 'IN', 'indian': 'IN', bharat: 'IN',
  'united states': 'US', usa: 'US', 'us only': 'US',
  'united states of america': 'US', 'united kingdom': 'GB', uk: 'GB',
  england: 'GB', britain: 'GB', 'great britain': 'GB',
  canada: 'CA', australia: 'AU', 'new zealand': 'NZ',
  germany: 'DE', france: 'FR', netherlands: 'NL', spain: 'ES',
  ireland: 'IE', poland: 'PL', portugal: 'PT', italy: 'IT',
  singapore: 'SG', japan: 'JP', 'south korea': 'KR', china: 'CN',
  philippines: 'PH', indonesia: 'ID', malaysia: 'MY', vietnam: 'VN',
  pakistan: 'PK', bangladesh: 'BD', 'sri lanka': 'LK', nepal: 'NP',
  'united arab emirates': 'AE', uae: 'AE', 'saudi arabia': 'SA',
  'south africa': 'ZA', nigeria: 'NG', kenya: 'KE', brazil: 'BR',
  mexico: 'MX', argentina: 'AR', switzerland: 'CH', sweden: 'SE',
  norway: 'NO', denmark: 'DK', finland: 'FI', belgium: 'BE',
  austria: 'AT', israel: 'IL', turkey: 'TR', egypt: 'EG',
  colombia: 'CO', chile: 'CL', peru: 'PE', uruguay: 'UY',
  ecuador: 'EC', bolivia: 'BO', paraguay: 'PY', venezuela: 'VE',
  'costa rica': 'CR', panama: 'PA', guatemala: 'GT',
  'dominican republic': 'DO', 'czech republic': 'CZ', czechia: 'CZ',
  romania: 'RO', ukraine: 'UA', hungary: 'HU', greece: 'GR',
  bulgaria: 'BG', croatia: 'HR', serbia: 'RS', estonia: 'EE',
  latvia: 'LV', lithuania: 'LT', slovakia: 'SK', slovenia: 'SI',
  taiwan: 'TW', 'hong kong': 'HK', thailand: 'TH', qatar: 'QA',
  kuwait: 'KW', bahrain: 'BH', oman: 'OM', jordan: 'JO',
  lebanon: 'LB', ghana: 'GH', uganda: 'UG', tanzania: 'TZ',
  morocco: 'MA', tunisia: 'TN', luxembourg: 'LU', iceland: 'IS',
}

export const COUNTRY_NAMES: Record<string, string> = {
  IN: 'India', US: 'United States', GB: 'United Kingdom', CA: 'Canada',
  AU: 'Australia', NZ: 'New Zealand', DE: 'Germany', FR: 'France',
  NL: 'Netherlands', ES: 'Spain', IE: 'Ireland', PL: 'Poland',
  PT: 'Portugal', IT: 'Italy', SG: 'Singapore', JP: 'Japan',
  KR: 'South Korea', CN: 'China', PH: 'Philippines', ID: 'Indonesia',
  MY: 'Malaysia', VN: 'Vietnam', PK: 'Pakistan', BD: 'Bangladesh',
  LK: 'Sri Lanka', NP: 'Nepal', AE: 'United Arab Emirates',
  SA: 'Saudi Arabia', ZA: 'South Africa', NG: 'Nigeria', KE: 'Kenya',
  BR: 'Brazil', MX: 'Mexico', AR: 'Argentina', CH: 'Switzerland',
  SE: 'Sweden', NO: 'Norway', DK: 'Denmark', FI: 'Finland',
  BE: 'Belgium', AT: 'Austria', IL: 'Israel', TR: 'Turkey',
  EG: 'Egypt', CO: 'Colombia', CL: 'Chile', PE: 'Peru',
  QA: 'Qatar', KW: 'Kuwait', BH: 'Bahrain', OM: 'Oman',
}

// Mirrors jobpipeline/sources/jooble.py so Explore searches the same roles as
// the batch pipeline, including aspirational learning interests.
export const SEARCH_PHRASES: Record<string, string[]> = {
  ai_training_annotation: ['data annotator', 'ai trainer', 'data labeling', 'rlhf', 'prompt engineer'],
  qa_quality: ['quality analyst', 'qa analyst', 'qa engineer', 'quality assurance'],
  customer_success: ['customer success manager', 'customer support', 'customer success specialist'],
  trust_and_safety: ['trust and safety analyst', 'content moderator', 'policy analyst'],
  operations: ['operations manager', 'operations analyst', 'operations specialist'],
  kyc_transactions: ['kyc analyst', 'transaction analyst', 'fraud analyst', 'aml analyst'],
  inside_sales_bd: ['business development executive', 'inside sales', 'sales development representative'],
  team_lead_management: ['team lead', 'technical lead', 'qa lead', 'annotation lead'],
  fraud_compliance: ['fraud analyst', 'compliance analyst', 'risk analyst', 'aml analyst'],
  gis_geospatial: ['gis analyst', 'geospatial analyst', 'mapping analyst'],
  process_excellence: ['process excellence', 'process improvement', 'six sigma', 'continuous improvement'],
  operations_management: ['operations manager', 'service delivery manager', 'business operations'],
  ai_program_management: ['rlhf lead', 'ai program manager', 'model evaluation lead', 'red team lead'],
  bpo_kpo: ['process associate', 'process executive', 'senior process executive', 'customer service associate', 'customer support associate', 'technical support associate', 'helpdesk associate', 'voice process', 'non-voice', 'inbound', 'outbound', 'collections analyst'],
  frontend_engineering: ['frontend engineer', 'react developer', 'vue developer', 'angular developer', 'ui engineer'],
  backend_engineering: ['backend engineer', 'python developer', 'java developer', 'go developer', 'api engineer'],
  full_stack_engineering: ['full stack engineer', 'fullstack developer', 'full stack developer'],
  devops_platform_engineering: ['devops engineer', 'platform engineer', 'kubernetes engineer', 'ci/cd engineer'],
  cloud_engineering: ['cloud engineer', 'aws engineer', 'gcp engineer', 'azure engineer', 'cloud architect'],
  site_reliability_engineering: ['site reliability engineer', 'sre', 'reliability engineer', 'observability engineer'],
  infrastructure_engineering: ['infrastructure engineer', 'systems engineer', 'linux engineer', 'devops engineer'],
  data_engineering: ['data engineer', 'data pipeline engineer', 'etl engineer', 'analytics engineer'],
  data_analysis: ['data analyst', 'business analyst', 'sql analyst', 'product analyst'],
  technical_support_engineering: ['technical support engineer', 'support engineer', 'l2 support', 'production support'],
}

const WORLDWIDE_TERMS = [
  'worldwide', 'world-wide', 'anywhere', 'any location', 'global remote',
  'remote worldwide', 'work from anywhere', 'location independent',
  'globally remote', 'remote - global',
]
const REMOTE_TERMS = [
  'remote', 'work from home', 'wfh', 'telecommute', 'distributed',
  'home based', 'home-based', 'virtual',
]

export interface CountryQuery {
  codes: string[]
  names: string[]
  worldwide: boolean
}

export function parseList(value: unknown): string[] {
  if (Array.isArray(value)) {
    return value.map((v) => String(v).trim()).filter(Boolean)
  }
  return String(value ?? '')
    .split(',')
    .map((v) => v.trim())
    .filter(Boolean)
}

/** Accept ISO codes, country names, or "worldwide" in any casing. */
export function resolveCountries(input: string[]): CountryQuery {
  const codes: string[] = []
  const names: string[] = []
  let worldwide = false
  for (const raw of input) {
    const value = raw.trim()
    const key = value.toLowerCase()
    if (key === 'worldwide' || key === 'world' || key === 'global' || key === 'ww') {
      worldwide = true
      continue
    }
    if (/^[a-z]{2}$/.test(key)) {
      codes.push(key.toUpperCase())
      continue
    }
    const code = COUNTRY_CODES[key]
    if (code) {
      codes.push(code)
    } else {
      // Unknown free-form location: still useful as a text match.
      names.push(value)
    }
  }
  return { codes: [...new Set(codes)], names, worldwide }
}

export function countryName(code: string | null | undefined): string {
  if (!code) return 'Worldwide / unspecified'
  return COUNTRY_NAMES[code.toUpperCase()] ?? code.toUpperCase()
}

export interface GeoGuess {
  countryCode: string | null
  isRemote: boolean
  scope: 'worldwide' | 'country' | 'unknown'
}

/** Lightweight geo classification for live results (the full gate is Python). */
export function guessGeo(location: string | null | undefined,
                         countryCode?: string | null): GeoGuess {
  const loc = String(location ?? '').toLowerCase()
  const explicit = String(countryCode ?? '').trim().toUpperCase() || null
  const worldwide = WORLDWIDE_TERMS.some((t) => loc.includes(t))
  const remote = REMOTE_TERMS.some((t) => loc.includes(t))
  if (worldwide && !explicit) return { countryCode: null, isRemote: true, scope: 'worldwide' }
  if (explicit) return { countryCode: explicit, isRemote: remote, scope: 'country' }
  for (const [name, code] of Object.entries(COUNTRY_CODES)) {
    if (name.length > 3 && loc.includes(name)) {
      return { countryCode: code, isRemote: remote, scope: 'country' }
    }
  }
  return { countryCode: null, isRemote: remote, scope: remote ? 'unknown' : 'country' }
}

export function phraseForFunction(fn: string, index = 0): string {
  const phrases = SEARCH_PHRASES[fn] ?? [fn.replace(/_/g, ' ')]
  return phrases[index % phrases.length]
}

export function searchTerms(functions: string[], query: string): string[] {
  if (query) return [query]
  const terms = functions.map((fn) => phraseForFunction(fn)).filter(Boolean)
  return [...new Set(terms)].slice(0, 8)
}

export function functionFromTitle(title: string, functions: string[]): string | null {
  const low = String(title ?? '').toLowerCase()
  for (const fn of functions) {
    if ((SEARCH_PHRASES[fn] ?? []).some((p) => low.includes(p))) return fn
  }
  return null
}

export function stripHtml(value: string | null | undefined): string {
  return String(value ?? '')
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/\s+/g, ' ')
    .trim()
}

export function normTitle(title: string): string {
  return String(title ?? '').toLowerCase()
    .replace(/\([^)]*\)/g, ' ')
    .replace(/\[[^\]]*\]/g, ' ')
    .replace(/[^a-z0-9+#./ -]/g, ' ')
    .replace(/\s+/g, ' ').trim()
}

export function normCompany(name: string): string {
  return String(name ?? '').toLowerCase().trim()
    .replace(/\b(inc|llc|ltd|limited|pvt|private|corp|corporation|co|gmbh|technologies|technology|solutions|services|group|labs)\b/g, ' ')
    .replace(/[^a-z0-9]+/g, ' ')
    .replace(/\s+/g, ' ').trim()
}

/** Same 16-char SHA-1 key as jobpipeline.models.dedup_key. */
export async function dedupKey(title: string, company: string,
                               location?: string | null): Promise<string> {
  const base = [
    normTitle(title),
    normCompany(company),
    String(location ?? '').toLowerCase().trim(),
    '',
  ].join('|')
  const bytes = new TextEncoder().encode(base)
  const digest = await crypto.subtle.digest('SHA-1', bytes)
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('').slice(0, 16)
}

export function parseDate(value: unknown): string | null {
  if (!value) return null
  const d = new Date(String(value))
  return Number.isFinite(d.getTime()) ? d.toISOString() : null
}

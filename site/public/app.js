'use strict';

/* JobPlume dashboard — vanilla JS, no bundle.
 *
 * Live mode talks to /api/* (Cloudflare Pages Functions behind Access).
 * Demo mode loads /demo/snapshot.json so the UI is inspectable without a
 * database. Mutations are disabled in demo mode instead of failing silently.
 */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const KNOWN_FUNCTIONS_PRIMARY = [
  ['ai_training_annotation', 'AI training / annotation'],
  ['qa_quality', 'QA / quality'],
  ['customer_success', 'Customer success'],
  ['trust_and_safety', 'Trust & safety'],
  ['operations', 'Operations'],
  ['kyc_transactions', 'KYC / transactions'],
  ['inside_sales_bd', 'Inside sales / BD'],
  ['team_lead_management', 'Team lead / management'],
  ['fraud_compliance', 'Fraud / compliance / risk'],
  ['gis_geospatial', 'GIS / geospatial / mapping'],
  ['process_excellence', 'Process excellence / CI'],
  ['operations_management', 'Operations management'],
  ['ai_program_management', 'AI program / RLHF lead'],
];

const KNOWN_FUNCTIONS_ASPIRATIONAL = [
  ['frontend_engineering', 'Frontend engineering'],
  ['backend_engineering', 'Backend engineering'],
  ['full_stack_engineering', 'Full stack engineering'],
  ['devops_platform_engineering', 'DevOps / Platform engineering'],
  ['cloud_engineering', 'Cloud engineering'],
  ['site_reliability_engineering', 'Site reliability engineering'],
  ['infrastructure_engineering', 'Infrastructure / systems'],
  ['data_engineering', 'Data engineering'],
  ['data_analysis', 'Data analysis / analytics'],
  ['technical_support_engineering', 'Technical support engineering'],
];

function KNOWN_FUNCTIONS() {
  return [...KNOWN_FUNCTIONS_PRIMARY, ...KNOWN_FUNCTIONS_ASPIRATIONAL];
}

const BANDS = [
  ['lead_manager', 'Lead / Manager'],
  ['senior', 'Senior'],
  ['mid', 'Mid'],
  ['entry', 'Entry'],
];

const STATE_LABELS = {
  QUEUED: 'Queued', DELIVERED: 'Delivered', SAVED: 'Saved',
  APPLIED: 'Applied', SKIPPED: 'Skipped', REJECTED: 'Rejected',
};

const state = {
  tab: 'today',
  live: false,
  demoReason: '',
  criteria: null,
  counts: { strong: 0, total: 0, applied: 0, delivered: 0, tier_a: 0, tier_b: 0 },
  stats: null,
  jobs: [],
  jobTotal: 0,
  allDemoJobs: [],
  runs: [],
  sources: [],
  filters: { state: 'QUEUED', tier: '', function: '', source: '', q: '', sort: 'score' },
  page: { limit: 50, offset: 0 },
  criteriaDirty: false,
};

/* ---------------------------------------------------------------- helpers */
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[ch]);
}

function num(value, fallback = 0) {
  const n = Number(value);
  return Number.isFinite(n) ? n : fallback;
}

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

function money(value, currency) {
  if (value === null || value === undefined || value === '') return '';
  const n = Number(value);
  if (!Number.isFinite(n)) return '';
  const opts = { maximumFractionDigits: 0 };
  if (currency) { opts.style = 'currency'; opts.currency = currency; }
  try {
    return new Intl.NumberFormat(currency === 'INR' ? 'en-IN' : 'en-US', opts).format(n);
  } catch {
    return `${currency ?? ''} ${Math.round(n)}`.trim();
  }
}

function salary(row) {
  const a = row.salary_min;
  const b = row.salary_max;
  if ((a === null || a === undefined) && (b === null || b === undefined)) {
    return '<span class="muted">pay n/a</span>';
  }
  const c = row.salary_currency || '';
  const range = a != null && b != null ? `${money(a, c)}–${money(b, c)}` : money(a ?? b, c);
  const suffix = { year: '/yr', month: '/mo', week: '/wk', day: '/day', hour: '/hr' }[row.salary_period] || '';
  const basis = row.salary_basis === 'take_home' ? '<span class="muted"> take-home</span>' : '';
  return `${range}${suffix}${basis}`;
}

function age(iso) {
  if (!iso) return '<span class="muted">—</span>';
  const then = new Date(iso).getTime();
  if (!Number.isFinite(then)) return '<span class="muted">—</span>';
  const hours = Math.max(0, (Date.now() - then) / 36e5);
  if (hours < 1) return 'just now';
  if (hours < 24) return `${Math.floor(hours)}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 14) return `${days}d ago`;
  const weeks = Math.floor(days / 7);
  return `${weeks}w ago`;
}

function dateTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  return Number.isFinite(d.getTime()) ? d.toLocaleString() : esc(iso);
}

function duration(run) {
  if (!run.started_at || !run.finished_at) return '—';
  const a = new Date(run.started_at).getTime();
  const b = new Date(run.finished_at).getTime();
  if (!Number.isFinite(a) || !Number.isFinite(b)) return '—';
  const secs = Math.max(0, Math.round((b - a) / 1000));
  return secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m ${secs % 60}s`;
}

function tierBadge(tier) {
  const t = tier || 'C';
  return `<span class="tier tier-${esc(t)}">${esc(t)}</span>`;
}

function chips(text, kind) {
  return String(text || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
    .slice(0, 10)
    .map((s) => `<span class="chip ${kind}">${esc(s)}</span>`)
    .join('');
}

function toast(message, kind = 'ok') {
  const node = document.createElement('div');
  node.className = `toast toast-${kind}`;
  node.textContent = message;
  $('#toasts').appendChild(node);
  setTimeout(() => node.remove(), 4200);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    cache: 'no-store',
    ...options,
    headers: {
      accept: 'application/json',
      'content-type': 'application/json',
      ...(options.headers || {}),
    },
  });
  const text = await response.text();
  let data = {};
  if (text) {
    try { data = JSON.parse(text); } catch { data = { detail: text.slice(0, 300) }; }
  }
  if (!response.ok) {
    const error = new Error(data.detail || data.error || `HTTP ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return data;
}

/* ------------------------------------------------------------------- boot */
async function boot() {
  bind();
  renderChrome();
  try {
    const [criteria, stats] = await Promise.all([api('/api/criteria'), api('/api/stats')]);
    state.criteria = criteria;
    state.live = true;
    applyCounts(stats.counts);
    state.stats = stats.stats;
  } catch (error) {
    await loadDemo(error);
  }
  renderChrome();
  setTab(location.hash.replace('#', '') || 'today');
}

async function loadDemo(error) {
  state.demoReason = error?.status === 401
    ? 'API locked — sign in through Access for live data'
    : 'Demo snapshot — API not reachable';
  try {
    const response = await fetch('/demo/snapshot.json', { cache: 'no-store' });
    if (!response.ok) throw new Error(`demo snapshot HTTP ${response.status}`);
    const snap = await response.json();
    state.criteria = { version: snap.criteria.version, document: snap.criteria.document };
    state.allDemoJobs = snap.jobs || [];
    state.runs = snap.runs || [];
    state.sources = snap.sources || [];
    state.stats = snap.stats;
    applyCounts(snap.counts);
  } catch (demoError) {
    toast(`No data source: ${demoError.message}`, 'error');
  }
}

function applyCounts(counts) {
  state.counts = { ...state.counts, ...(counts || {}) };
  const badge = $('#badge-strong');
  if (badge) badge.textContent = state.counts.strong ?? 0;
}

function renderChrome() {
  const mode = $('#mode-badge');
  if (!mode) return;
  mode.classList.toggle('hidden', state.live);
  mode.textContent = state.live ? '' : (state.demoReason || 'demo');
  mode.title = state.live ? '' : 'Mutations are disabled. Deploy the API to edit.';
  $('#scan-btn').title = state.live
    ? 'Dispatch the GitHub Actions scan workflow'
    : 'Demo mode: deploy the API to dispatch scans';
  if (state.criteria) {
    $('#criteria-version').textContent = `v${state.criteria.version}`;
  }
}

/* ------------------------------------------------------------------- tabs */
function setTab(tab) {
  if (!['today', 'jobs', 'criteria', 'runs'].includes(tab)) tab = 'today';
  state.tab = tab;
  $$('.tab').forEach((button) => {
    const active = button.dataset.tab === tab;
    button.classList.toggle('is-active', active);
    button.setAttribute('aria-selected', String(active));
  });
  $$('.view').forEach((view) => view.classList.toggle('hidden', view.id !== `view-${tab}`));
  history.replaceState(null, '', `#${tab}`);

  if (tab === 'today') loadToday();
  if (tab === 'jobs') loadJobs();
  if (tab === 'criteria') renderCriteria();
  if (tab === 'runs') loadRuns();
}

/* ------------------------------------------------------------------ today */
async function loadToday() {
  const list = $('#today-list');
  if (!state.criteria) {
    list.innerHTML = empty('Criteria unavailable', 'The API did not return a criteria document.');
    return;
  }
  list.innerHTML = skeleton(3);
  try {
    let rows;
    if (state.live) {
      const data = await api('/api/jobs?state=QUEUED&tier=A&limit=30&sort=score');
      rows = data.jobs;
    } else {
      rows = state.allDemoJobs
        .filter((j) => j.state === 'QUEUED' && j.tier === 'A')
        .sort((a, b) => num(b.score) - num(a.score))
        .slice(0, 30);
    }
    state.jobs = rows;
    renderSummary();
    $('#today-sub').textContent = rows.length
      ? `${rows.length} strong matches ready to apply.`
      : 'No strong matches queued right now.';
    list.innerHTML = rows.length
      ? rows.map(card).join('')
      : empty('Nothing strong today', 'Run a scan or widen the criteria. Tier B rows stay in All jobs.');
  } catch (error) {
    list.innerHTML = empty('Could not load matches', error.message);
  }
}

function renderSummary() {
  const c = state.counts;
  $('#summary').innerHTML = [
    ['strong', c.strong ?? 0],
    ['queued', c.queued ?? c.total ?? 0],
    ['applied', c.applied ?? 0],
    ['delivered', c.delivered ?? 0],
  ].map(([label, value]) => `
    <div class="stat"><b>${esc(value)}</b><span>${esc(label)}</span></div>
  `).join('');
}

function card(row) {
  const id = num(row.user_job_id ?? row.id);
  const applyUrl = row.apply_url || row.url || '';
  const matched = chips(row.matched_skills, 'chip-good');
  const missing = chips(row.missing_skills, 'chip-miss');
  return `
    <article class="job-card" data-id="${id}">
      <div class="card-top">
        <div class="card-title">
          <h2><a href="${esc(row.url)}" target="_blank" rel="noopener">${esc(row.title)}</a></h2>
          <p class="company">${esc(row.company)}${row.location ? ` · ${esc(row.location)}` : ''}</p>
        </div>
        <div class="score"><b>${Math.round(num(row.score))}</b><span>score</span></div>
      </div>
      <div class="chip-row">
        <span class="chip">💰 ${salary(row)}</span>
        <span class="chip">🕒 ${age(row.posted_at)}</span>
        <span class="chip">${esc(row.source || 'unknown')}</span>
        ${row.remote_scope ? `<span class="chip">🌍 ${esc(row.remote_scope)}</span>` : ''}
        ${row.seniority_band ? `<span class="chip">${esc(row.seniority_band)}</span>` : ''}
      </div>
      ${row.reason ? `<p class="reason">${esc(row.reason)}</p>` : ''}
      ${(matched || missing) ? `<div class="chip-row skills">${matched}${missing}</div>` : ''}
      <div class="card-actions">
        <a class="btn btn-primary" href="${esc(applyUrl)}" target="_blank" rel="noopener">Apply →</a>
        <button class="btn" data-act="SAVED" data-id="${id}">Save</button>
        <button class="btn" data-act="APPLIED" data-id="${id}">Mark applied</button>
        <button class="btn btn-quiet" data-act="SKIPPED" data-id="${id}">Not for me</button>
      </div>
    </article>
  `;
}

/* --------------------------------------------------------------- all jobs */
async function loadJobs() {
  const body = $('#jobs-body');
  body.innerHTML = `<tr><td colspan="9">${skeleton(1, 'row')}</td></tr>`;
  const filters = readFilters();
  state.filters = filters;

  try {
    if (state.live) {
      const query = new URLSearchParams();
      query.set('state', filters.state);
      if (filters.tier) query.set('tier', filters.tier);
      if (filters.function) query.set('function', filters.function);
      if (filters.source) query.set('source', filters.source);
      if (filters.q) query.set('q', filters.q);
      query.set('sort', filters.sort);
      query.set('limit', String(state.page.limit));
      query.set('offset', String(state.page.offset));
      const data = await api(`/api/jobs?${query}`);
      state.jobs = data.jobs;
      state.jobTotal = data.total;
    } else {
      const rows = filterDemo(filters);
      state.jobTotal = rows.length;
      state.jobs = rows.slice(state.page.offset, state.page.offset + state.page.limit);
    }
    renderJobsTable();
  } catch (error) {
    body.innerHTML = `<tr><td colspan="9" class="empty-cell">${esc(error.message)}</td></tr>`;
  }
}

function readFilters() {
  const form = $('#jobs-filters');
  const data = new FormData(form);
  return {
    state: String(data.get('state') || 'QUEUED'),
    tier: String(data.get('tier') || ''),
    function: String(data.get('function') || ''),
    source: String(data.get('source') || ''),
    q: String(data.get('q') || '').trim(),
    sort: String(data.get('sort') || 'score'),
  };
}

function filterDemo(filters) {
  let rows = state.allDemoJobs.slice();
  if (filters.state !== 'ANY') rows = rows.filter((j) => j.state === filters.state);
  if (filters.tier) rows = rows.filter((j) => j.tier === filters.tier);
  if (filters.function) rows = rows.filter((j) => j.function === filters.function);
  if (filters.source) rows = rows.filter((j) => j.source === filters.source);
  if (filters.q) {
    const needle = filters.q.toLowerCase();
    rows = rows.filter((j) => `${j.title} ${j.company}`.toLowerCase().includes(needle));
  }
  const sorters = {
    score: (a, b) => num(b.score) - num(a.score),
    recent: (a, b) => String(b.posted_at || '').localeCompare(String(a.posted_at || '')),
    pay: (a, b) => num(b.salary_max) - num(a.salary_max),
    company: (a, b) => String(a.company).localeCompare(String(b.company)),
  };
  return rows.sort(sorters[filters.sort] || sorters.score);
}

function renderJobsTable() {
  const body = $('#jobs-body');
  const rows = state.jobs;
  if (!rows.length) {
    body.innerHTML = '<tr><td colspan="9" class="empty-cell">No jobs match these filters.</td></tr>';
  } else {
    body.innerHTML = rows.map((row) => {
      const id = num(row.user_job_id ?? row.id);
      return `
        <tr data-id="${id}">
          <td>${tierBadge(row.tier)}</td>
          <td class="num">${Math.round(num(row.score))}</td>
          <td>
            <a class="role" href="${esc(row.url)}" target="_blank" rel="noopener">${esc(row.title)}</a>
            <div class="muted small">${esc(row.company)}</div>
          </td>
          <td class="small">${esc(row.location || '—')}</td>
          <td class="small">${salary(row)}</td>
          <td class="small">${esc(row.source || '—')}</td>
          <td class="small">${age(row.posted_at)}</td>
          <td class="small">${esc(STATE_LABELS[row.state] || row.state || '—')}</td>
          <td class="actions">
            <a class="icon-btn" href="${esc(row.apply_url || row.url)}" target="_blank" rel="noopener" title="Open apply">↗</a>
            <button class="icon-btn" data-act="APPLIED" data-id="${id}" title="Mark applied">✓</button>
            <button class="icon-btn" data-act="SKIPPED" data-id="${id}" title="Skip">✕</button>
          </td>
        </tr>
      `;
    }).join('');
  }

  const start = state.jobTotal ? state.page.offset + 1 : 0;
  const end = Math.min(state.page.offset + rows.length, state.jobTotal);
  const hasPrev = state.page.offset > 0;
  const hasNext = state.page.offset + state.page.limit < state.jobTotal;
  $('#jobs-pager').innerHTML = `
    <span class="sub">${start}–${end} of ${state.jobTotal}</span>
    <div class="head-actions">
      <button class="btn" data-page="prev" ${hasPrev ? '' : 'disabled'}>← Prev</button>
      <button class="btn" data-page="next" ${hasNext ? '' : 'disabled'}>Next →</button>
    </div>
  `;
}

/* --------------------------------------------------------------- criteria */
function renderCriteria() {
  const doc = state.criteria?.document;
  const form = $('#criteria-form');
  if (!doc) {
    form.innerHTML = empty('Criteria unavailable', 'No criteria document was returned.');
    return;
  }
  $('#criteria-version').textContent = `v${state.criteria.version}`;

  // Handle both legacy (array) and new (object with primary/aspirational) formats
  const fns = doc.functions || {};
  const primaryFns = Array.isArray(fns) ? fns : (fns.primary || []);
  const aspirationalFns = Array.isArray(fns) ? [] : (fns.aspirational || []);

  // Build checkboxes for primary functions
  const primaryFuncs = KNOWN_FUNCTIONS_PRIMARY.map(([key, label]) => `
    <label class="check primary-fn">
      <input type="checkbox" name="fn_primary" value="${esc(key)}" ${primaryFns.includes(key) ? 'checked' : ''} />
      <span>${esc(label)}</span>
      <code>${esc(key)}</code>
    </label>`).join('');

  // Build checkboxes for aspirational functions
  const aspirationalFuncs = KNOWN_FUNCTIONS_ASPIRATIONAL.map(([key, label]) => `
    <label class="check aspirational-fn">
      <input type="checkbox" name="fn_aspirational" value="${esc(key)}" ${aspirationalFns.includes(key) ? 'checked' : ''} />
      <span>${esc(label)}</span>
      <code>${esc(key)}</code>
    </label>`).join('');

  const domains = Object.entries(doc.domains || {}).map(([name, spec]) => `
    <div class="domain-row" data-domain="${esc(name)}">
      <div>
        <b>${esc(name)}</b>
        <div class="muted small">${spec.strict ? 'hard gate' : 'soft boost'}</div>
      </div>
      <label class="field narrow"><span>Boost</span>
        <input type="number" data-domain-boost value="${num(spec.boost)}" min="-50" max="50" step="1" />
      </label>
      <label class="check"><input type="checkbox" data-domain-strict ${spec.strict ? 'checked' : ''} /><span>Strict</span></label>
    </div>
  `).join('');

  const seniority = BANDS.map(([key, label]) => `
    <div class="band-row">
      <div><b>${esc(label)}</b><div class="muted small">${esc(key)}</div></div>
      <label class="check"><input type="checkbox" data-allow="${esc(key)}" ${doc.seniority?.allow?.includes(key) ? 'checked' : ''} /><span>Allow</span></label>
      <label class="check"><input type="checkbox" data-reject="${esc(key)}" ${doc.seniority?.reject?.includes(key) ? 'checked' : ''} /><span>Reject</span></label>
    </div>
  `).join('');

  const payLanes = Object.entries(doc.pay?.lanes || {}).map(([lane, spec]) => `
    <div class="panel lane" data-lane="${esc(lane)}">
      <div class="panel-head">
        <h3>${esc(lane.replace(/_/g, ' '))}</h3>
        <span class="muted small">${esc(spec.currency || '')} · ${esc(spec.period || '')} · ${esc(spec.basis || '')}</span>
      </div>
      <div class="lane-grid">
        <label class="field"><span>Floor</span><input type="number" data-lane-min value="${num(spec.min)}" min="0" step="1000" /></label>
        <label class="field"><span>Ceiling</span><input type="number" data-lane-max value="${num(spec.max)}" min="0" step="1000" /></label>
        <label class="field"><span>Currency</span>
          <select data-lane-cur>
            ${['INR', 'USD', 'EUR', 'GBP'].map((c) => `<option ${spec.currency === c ? 'selected' : ''}>${c}</option>`).join('')}
          </select>
        </label>
        <label class="field"><span>Period</span>
          <select data-lane-period>
            ${['month', 'year', 'day', 'hour'].map((p) => `<option ${spec.period === p ? 'selected' : ''}>${p}</option>`).join('')}
          </select>
        </label>
        <label class="check"><input type="checkbox" data-lane-min-on ${spec.enforce_min ? 'checked' : ''} /><span>Hard floor</span></label>
        <label class="check"><input type="checkbox" data-lane-max-on ${spec.enforce_max ? 'checked' : ''} /><span>Hard ceiling</span></label>
      </div>
    </div>
  `).join('');

  const geo = doc.geo || {};
  form.innerHTML = `
    <div class="panel">
      <div class="panel-head"><h2>Primary functions (hard gate)</h2><span class="muted small">from resume — title must match one</span></div>
      <div class="check-grid">${primaryFuncs}</div>
    </div>

    <div class="panel">
      <div class="panel-head"><h2>Aspirational functions (score boost only)</h2><span class="muted small">learning interests — boosts ranking, not a gate</span></div>
      <div class="check-grid">${aspirationalFuncs}</div>
    </div>

    <div class="panel">
      <div class="panel-head"><h2>Domains</h2><span class="muted small">soft boost; strict turns a domain into a gate</span></div>
      <div class="domain-list">${domains || '<p class="muted">No domains configured.</p>'}</div>
    </div>

    <div class="panel">
      <div class="panel-head"><h2>Seniority</h2><span class="muted small">allow and reject are enforced after function</span></div>
      <div class="domain-list">${seniority}</div>
    </div>

    <div class="panel">
      <div class="panel-head"><h2>Pay floors</h2><span class="muted small">take-home, per lane — CTC is not take-home</span></div>
      <div class="lane-list">${payLanes}</div>
      <div class="lane-grid global-pay">
        <label class="field"><span>CTC factor</span><input type="number" data-pay="ctc_factor" value="${num(doc.pay?.ctc_factor, 0.75)}" min="0.1" max="1" step="0.05" /></label>
        <label class="field"><span>Unknown pay</span>
          <select data-pay="unknown_policy">
            ${['deprioritize', 'reject', 'allow'].map((v) => `<option ${doc.pay?.unknown_policy === v ? 'selected' : ''}>${v}</option>`).join('')}
          </select>
        </label>
        <label class="field"><span>Compare currency</span>
          <select data-pay="compare_currency">
            ${['INR', 'USD'].map((c) => `<option ${doc.pay?.compare_currency === c ? 'selected' : ''}>${c}</option>`).join('')}
          </select>
        </label>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head"><h2>Geography</h2><span class="muted small">Lane A = global remote; Lane B = India with WFH signal</span></div>
      <div class="geo-grid">
        <label class="check"><input type="checkbox" data-geo="lane_a.enabled" ${geo.lane_a?.enabled ? 'checked' : ''} /><span>Lane A enabled</span></label>
        <label class="check"><input type="checkbox" data-geo="lane_a.require_worldwide" ${geo.lane_a?.require_worldwide ? 'checked' : ''} /><span>Require worldwide</span></label>
        <label class="check"><input type="checkbox" data-geo="lane_b.enabled" ${geo.lane_b?.enabled ? 'checked' : ''} /><span>Lane B enabled</span></label>
        <label class="check"><input type="checkbox" data-geo="lane_b.allow_onsite" ${geo.lane_b?.allow_onsite ? 'checked' : ''} /><span>Allow onsite</span></label>
        <label class="check"><input type="checkbox" data-geo="lane_b.allow_hybrid" ${geo.lane_b?.allow_hybrid ? 'checked' : ''} /><span>Allow hybrid</span></label>
        <label class="check"><input type="checkbox" data-geo="lane_b.require_wfh_signal" ${geo.lane_b?.require_wfh_signal ? 'checked' : ''} /><span>Require WFH signal</span></label>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head"><h2>Gates and ranking</h2><span class="muted small">freshness, quality, score</span></div>
      <div class="lane-grid">
        <label class="field"><span>Max age (days)</span><input type="number" data-num="freshness.max_age_days" value="${num(doc.freshness?.max_age_days, 14)}" min="1" max="90" /></label>
        <label class="field"><span>Quality floor</span><input type="number" data-num="quality.min_score" value="${num(doc.quality?.min_score, 40)}" min="0" max="100" /></label>
        <label class="field"><span>Score threshold</span><input type="number" data-num="scoring.threshold" value="${num(doc.scoring?.threshold, 45)}" min="0" max="100" /></label>
        <label class="field"><span>Years experience</span><input type="number" data-num="operator.years_experience" value="${num(doc.operator?.years_experience, 10)}" min="0" max="50" /></label>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head"><h2>Delivery</h2><span class="muted small">Telegram gets at most the Tier A cap</span></div>
      <div class="lane-grid">
        <label class="field"><span>Tier A cap</span><input type="number" data-num="delivery.tier_a_cap" value="${num(doc.delivery?.tier_a_cap, 20)}" min="5" max="40" /></label>
        <label class="field"><span>Tier B batch</span><input type="number" data-num="delivery.tier_b_batch" value="${num(doc.delivery?.tier_b_batch, 80)}" min="0" max="500" /></label>
        <label class="field"><span>A min score</span><input type="number" data-num="delivery.tier_a_min_score" value="${num(doc.delivery?.tier_a_min_score, 30)}" min="0" max="100" /></label>
        <label class="field"><span>B min score</span><input type="number" data-num="delivery.tier_b_min_score" value="${num(doc.delivery?.tier_b_min_score, 18)}" min="0" max="100" /></label>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head"><h2>Negative keywords</h2><span class="muted small">one per line — scam and mismatch phrases</span></div>
      <label class="field"><textarea rows="7" data-negatives>${esc((doc.negative_keywords || []).join('\n'))}</textarea></label>
    </div>
  `;
  state.criteriaDirty = false;
  $('#criteria-status').textContent = 'No unsaved changes.';
}

function collectCriteria() {
  const doc = clone(state.criteria.document);
  const form = $('#criteria-form');

  // Save functions in new format: { primary: [], aspirational: [] }
  const primary = $$('input[name="fn_primary"]:checked', form).map((input) => input.value);
  const aspirational = $$('input[name="fn_aspirational"]:checked', form).map((input) => input.value);
  doc.functions = { primary, aspirational };

  // Legacy fallback for backward compatibility
  doc.functions_flat = [...primary, ...aspirational];

  const allow = $$('[data-allow]:checked', form).map((input) => input.dataset.allow);
  const reject = $$('[data-reject]:checked', form).map((input) => input.dataset.reject);
  doc.seniority = { ...(doc.seniority || {}), allow, reject };

  $$('.domain-row', form).forEach((row) => {
    const name = row.dataset.domain;
    if (!doc.domains[name]) return;
    doc.domains[name].boost = num($('[data-domain-boost]', row).value, 0);
    doc.domains[name].strict = $('[data-domain-strict]', row).checked;
  });

  $$('.lane[data-lane]', form).forEach((lane) => {
    const name = lane.dataset.lane;
    const spec = doc.pay.lanes[name] || {};
    doc.pay.lanes[name] = {
      ...spec,
      min: num($('[data-lane-min]', lane).value, spec.min),
      max: num($('[data-lane-max]', lane).value, spec.max),
      currency: $('[data-lane-cur]', lane).value,
      period: $('[data-lane-period]', lane).value,
      basis: spec.basis || 'take_home',
      enforce_min: $('[data-lane-min-on]', lane).checked,
      enforce_max: $('[data-lane-max-on]', lane).checked,
    };
  });

  $$('[data-pay]', form).forEach((input) => {
    const key = input.dataset.pay;
    doc.pay[key] = key === 'ctc_factor' ? num(input.value, 0.75) : input.value;
  });

  $$('[data-num]', form).forEach((input) => {
    const [section, key] = input.dataset.num.split('.');
    if (!doc[section]) doc[section] = {};
    doc[section][key] = num(input.value, doc[section]?.[key] ?? 0);
  });

  $$('[data-geo]', form).forEach((input) => {
    const [lane, key] = input.dataset.geo.split('.');
    if (!doc.geo[lane]) doc.geo[lane] = {};
    doc.geo[lane][key] = input.checked;
  });

  doc.negative_keywords = String($('[data-negatives]', form).value || '')
    .split('\n').map((s) => s.trim()).filter(Boolean);

  return doc;
}

async function saveCriteria() {
  if (!state.criteria) return;
  if (!state.live) return toast('Demo mode — deploy the API to save criteria', 'error');
  const document = collectCriteria();
  const status = $('#criteria-status');
  status.textContent = 'Saving…';
  try {
    const result = await api('/api/criteria', {
      method: 'PUT',
      body: JSON.stringify({ document, version: state.criteria.version }),
    });
    state.criteria = { version: result.version, document };
    renderChrome();
    renderCriteria();
    toast(`Criteria saved as v${result.version}`);
  } catch (error) {
    status.textContent = `Save failed: ${error.message}`;
    toast(error.message, 'error');
  }
}

/* ------------------------------------------------------------------- runs */
async function loadRuns() {
  if (state.live) {
    try {
      const [runs, stats] = await Promise.all([api('/api/runs?limit=20'), api('/api/stats')]);
      state.runs = runs.runs;
      state.sources = runs.sources;
      applyCounts(stats.counts);
      state.stats = stats.stats;
    } catch (error) {
      toast(error.message, 'error');
    }
  }
  renderRuns();
}

function renderRuns() {
  const c = state.counts;
  const funnel = state.stats?.funnel || [];
  const max = Math.max(1, ...funnel.map((f) => num(f.count)));
  $('#runs-summary').innerHTML = `
    <div class="stat"><b>${esc(c.strong ?? 0)}</b><span>strong queued</span></div>
    <div class="stat"><b>${esc(c.total ?? 0)}</b><span>total stored</span></div>
    <div class="stat"><b>${esc(c.applied ?? 0)}</b><span>applied</span></div>
    <div class="stat"><b>${esc(c.delivered ?? 0)}</b><span>delivered</span></div>
    <div class="funnel">
      ${funnel.map((f) => `
        <div class="funnel-row">
          <span>${esc(f.stage)}</span>
          <div class="bar"><i style="width:${Math.round((num(f.count) / max) * 100)}%"></i></div>
          <b>${esc(f.count)}</b>
        </div>
      `).join('') || '<span class="muted">No funnel data.</span>'}
    </div>
  `;

  $('#runs-body').innerHTML = (state.runs || []).length
    ? state.runs.map((run) => {
      const errors = Array.isArray(run.errors_json) ? run.errors_json.length : 0;
      return `
        <tr>
          <td>${esc(run.id)}</td>
          <td class="small">${dateTime(run.started_at)}</td>
          <td class="num">${esc(run.fetched ?? 0)}</td>
          <td class="num">${esc(run.new_jobs ?? 0)}</td>
          <td class="num">${esc(run.tier_a ?? 0)}/${esc(run.tier_b ?? 0)}</td>
          <td class="num">${esc(run.delivered ?? 0)}</td>
          <td class="num">${duration(run)}</td>
          <td class="small ${errors ? 'warn-text' : ''}">${errors || '—'}</td>
        </tr>`;
    }).join('')
    : '<tr><td colspan="8" class="empty-cell">No runs yet.</td></tr>';

  $('#sources-body').innerHTML = (state.sources || []).length
    ? state.sources.map((source) => `
      <tr>
        <td>${esc(source.source)}</td>
        <td><span class="status status-${esc(source.status || 'unknown')}">${esc(source.status || 'unknown')}</span></td>
        <td class="num">${esc(source.fetched_24h ?? 0)}</td>
        <td class="num">${esc(source.consecutive_failures ?? 0)}</td>
        <td class="small">${esc(source.last_error || '—')}</td>
      </tr>`).join('')
    : '<tr><td colspan="5" class="empty-cell">No source data yet.</td></tr>';
}

/* ---------------------------------------------------------------- actions */
async function mark(id, next, button) {
  if (!state.live) return toast('Demo mode — actions need the live API', 'error');
  button.disabled = true;
  try {
    await api('/api/actions', {
      method: 'POST',
      body: JSON.stringify({ job_id: id, state: next }),
    });
    toast(`Marked ${(STATE_LABELS[next] || next).toLowerCase()}`);
    if (state.tab === 'today') {
      await loadToday();
    } else {
      await loadJobs();
    }
    if (state.live) {
      const stats = await api('/api/stats');
      applyCounts(stats.counts);
      state.stats = stats.stats;
      renderSummary();
    }
  } catch (error) {
    button.disabled = false;
    toast(error.message, 'error');
  }
}

async function scanNow() {
  if (!state.live) return toast('Demo mode — deploy the API to dispatch scans', 'error');
  const button = $('#scan-btn');
  button.disabled = true;
  button.textContent = 'Dispatching…';
  try {
    await api('/api/scan', { method: 'POST' });
    toast('Scan dispatched. New matches appear in a few minutes.');
  } catch (error) {
    toast(error.message, 'error');
  } finally {
    button.disabled = false;
    button.textContent = 'Scan now';
  }
}

/* ------------------------------------------------------------------ utils */
function skeleton(count, kind = 'card') {
  if (kind === 'row') return '<span class="skeleton line"></span>';
  return Array.from({ length: count }, () => '<div class="skeleton card"></div>').join('');
}

function empty(title, detail) {
  return `<div class="empty"><b>${esc(title)}</b><span>${esc(detail)}</span></div>`;
}

function exportCsv() {
  if (!state.jobs.length) return toast('Nothing to export', 'error');
  const cols = ['tier', 'score', 'title', 'company', 'location', 'salary_min',
    'salary_max', 'salary_currency', 'salary_period', 'source', 'state',
    'posted_at', 'url'];
  const cell = (value) => `"${String(value ?? '').replace(/"/g, '""')}"`;
  const csv = [cols.join(','), ...state.jobs.map((row) => cols.map((c) => cell(row[c])).join(','))].join('\n');
  download(`jobplume-${new Date().toISOString().slice(0, 10)}.csv`, csv, 'text/csv');
}

function exportCriteria() {
  if (!state.criteria) return;
  download(`jobplume-criteria-v${state.criteria.version}.json`,
    JSON.stringify(state.criteria, null, 2), 'application/json');
}

function download(filename, text, type) {
  const blob = new Blob([text], { type });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

async function importCriteria(file) {
  try {
    const document = JSON.parse(await file.text());
    const payload = document.document || document;
    if (!payload.functions || !payload.pay) throw new Error('not a criteria document');
    state.criteria = { version: state.criteria?.version ?? 1, document: payload };
    renderCriteria();
    state.criteriaDirty = true;
    $('#criteria-status').textContent = 'Imported locally — review and save.';
    toast('Criteria imported');
  } catch (error) {
    toast(`Import failed: ${error.message}`, 'error');
  }
}

function populateFilters() {
  const fnSelect = $('#jobs-filters select[name="function"]');
  const sourceSelect = $('#jobs-filters select[name="source"]');
  const functions = state.criteria?.document?.functions || [];
  const known = new Map(KNOWN_FUNCTIONS);
  fnSelect.innerHTML = '<option value="">Any</option>' + functions
    .map((fn) => `<option value="${esc(fn)}">${esc(known.get(fn) || fn.replace(/_/g, ' '))}</option>`)
    .join('');
  const sources = new Set((state.stats?.by_source || []).map((s) => s.source));
  (state.jobs || []).forEach((j) => { if (j.source) sources.add(j.source); });
  sourceSelect.innerHTML = '<option value="">Any</option>' + Array.from(sources).sort()
    .map((source) => `<option value="${esc(source)}">${esc(source)}</option>`).join('');
}

/* ------------------------------------------------------------------ bind */
let searchTimer = null;

function bind() {
  document.addEventListener('click', (event) => {
    const tab = event.target.closest('[data-tab]');
    if (tab) return setTab(tab.dataset.tab);

    const action = event.target.closest('[data-act]');
    if (action) {
      event.preventDefault();
      return mark(num(action.dataset.id), action.dataset.act, action);
    }

    const page = event.target.closest('[data-page]');
    if (page) {
      state.page.offset = page.dataset.page === 'next'
        ? state.page.offset + state.page.limit
        : Math.max(0, state.page.offset - state.page.limit);
      return loadJobs();
    }
  });

  $('#scan-btn').addEventListener('click', scanNow);
  $('#runs-refresh').addEventListener('click', loadRuns);
  $('#export-btn').addEventListener('click', exportCsv);

  $('#jobs-filters').addEventListener('submit', (event) => event.preventDefault());
  $('#jobs-filters').addEventListener('change', () => {
    state.page.offset = 0;
    loadJobs();
  });
  $('#jobs-filters input[name="q"]').addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { state.page.offset = 0; loadJobs(); }, 250);
  });

  $('#criteria-save').addEventListener('click', saveCriteria);
  $('#criteria-export').addEventListener('click', exportCriteria);
  $('#criteria-import').addEventListener('change', (event) => {
    const file = event.target.files?.[0];
    if (file) importCriteria(file);
    event.target.value = '';
  });
  $('#criteria-reset').addEventListener('click', () => {
    renderCriteria();
    toast('Reverted unsaved edits');
  });
  $('#criteria-form').addEventListener('input', () => {
    state.criteriaDirty = true;
    const status = $('#criteria-status');
    if (status) status.textContent = 'Unsaved changes.';
  });

  window.addEventListener('hashchange', () => setTab(location.hash.replace('#', '') || 'today'));
}

boot().then(populateFilters).catch((error) => {
  console.error(error);
  toast(error.message, 'error');
});
                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          
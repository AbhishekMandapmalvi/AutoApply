/* MONITOR CONTROL - #monitor-control-root (#146)
   Pause, resume and "check now" for job monitoring, with the last and next
   check of every supported company. Contract: SAD-TASK-032 sections 6 and 8. */
import { t, getLocale } from './i18n.js';
import { apiJson, subscribe } from './live.js';

let els = null;
let status = null;       // last GET /api/monitor/status
let failure = '';        // message of the last failed request
let busy = false;        // one button action at a time
let sequence = 0;        // drops responses that arrive out of order

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  node.append(...children);
  return node;
}

/** A node whose text follows the locale (see _applyDataI18n). */
function label(tag, key, props = {}) {
  const node = el(tag, props);
  node.dataset.i18n = key;
  node.textContent = t(key);
  return node;
}

export function init() {
  const root = document.getElementById('monitor-control-root');
  if (!root) return;

  const state = el('p', { id: 'monitor-state' });
  const error = el('p', { className: 'alert-warning hidden', id: 'monitor-error' });
  const toggle = el('button', { type: 'button', className: 'btn btn-ghost btn-sm', id: 'monitor-toggle' });
  const runNow = label('button', 'monitor.run_now',
    { type: 'button', className: 'btn btn-ghost btn-sm', id: 'monitor-run-now' });
  toggle.addEventListener('click', () => act(status && status.paused ? 'resume' : 'pause'));
  runNow.addEventListener('click', () => act('run-now'));

  const rows = el('tbody');
  const head = el('tr', {}, ...['company', 'last', 'next', 'result'].map(name =>
    label('th', `monitor.column_${name}`, { scope: 'col' })));
  head.querySelectorAll('th').forEach(th => { th.style.textAlign = 'left'; });
  const table = el('table', {}, el('thead', {}, head), rows);
  table.style.cssText = 'width:100%;border-collapse:collapse;';
  const empty = label('p', 'monitor.no_companies', { className: 'text-dim hidden' });
  const scroller = el('div', { tabIndex: 0 }, table);
  scroller.setAttribute('role', 'region');
  scroller.dataset.i18nAriaLabel = 'monitor.schedule';
  scroller.setAttribute('aria-label', t('monitor.schedule'));
  scroller.style.cssText = 'max-height:260px;overflow:auto;margin-top:8px;';
  const summary = el('summary', { id: 'monitor-schedule' });
  summary.style.cursor = 'pointer';
  const details = el('details', {}, summary, empty, scroller);
  details.style.marginTop = '12px';

  const actions = el('div', { className: 'flex gap-sm' }, toggle, runNow);
  const text = el('div', {}, label('h3', 'monitor.title'), state);
  const header = el('div', { className: 'flex justify-between items-center gap-md' }, text, actions);
  header.style.flexWrap = 'wrap';
  const card = el('section', { className: 'card' }, header, error, details);
  card.style.marginBottom = '24px';
  card.setAttribute('aria-labelledby', 'monitor-title');
  text.firstChild.id = 'monitor-title';
  root.replaceChildren(card);

  els = { state, error, toggle, runNow, rows, empty, scroller, summary };
  render();
  subscribe('dashboard', ['monitor_status', 'postings_updated', 'watchlist_updated'], load);
}

export async function load() {
  if (!els) return;
  await request('/api/monitor/status');
}

async function request(url, options) {
  const mine = ++sequence;
  try {
    const data = await apiJson(url, options);
    if (mine !== sequence) return;
    status = data;
    failure = '';
  } catch (e) {
    if (mine !== sequence) return;
    failure = e.message;
    console.warn(`[monitor] ${url} failed:`, e);
  }
  render();
}

async function act(action) {
  if (busy || !status) return;
  busy = true;
  try {
    await request(`/api/monitor/${action}`, { method: 'POST' });
    if (action === 'run-now' && !failure) announce(t('monitor.run_now_started'));
    else announce(failure || stateText());
  } finally {
    busy = false;
  }
}

function announce(message) {
  const region = document.getElementById('screen-dashboard-status');
  if (region) region.textContent = message;
}

function stateText() {
  if (!status) return t('monitor.loading');
  if (status.paused) return t('monitor.state_paused');
  if (!status.running) return t('monitor.state_stopped');
  return t('monitor.state_running', { count: status.polls_per_day });
}

function when(iso) {
  return new Date(iso).toLocaleString(getLocale(), { dateStyle: 'short', timeStyle: 'short' });
}

function nextText(company) {
  if (status.paused) return t('monitor.state_paused_short');
  if (!company.next_poll_at) return t('monitor.not_scheduled');
  return new Date(company.next_poll_at) <= new Date()
    ? t('monitor.due_now') : when(company.next_poll_at);
}

function resultText(company) {
  if (!company.last_polled_at) return t('monitor.never_checked');
  if (company.last_poll_ok) return t('monitor.result_ok');
  const code = company.last_error_code;
  for (const key of [`common.errors.${code}`, `common.reason.${code}`]) {
    const message = t(key);
    if (message !== key) return message;
  }
  return t('monitor.result_failed');
}

function render() {
  els.error.textContent = failure;
  els.error.classList.toggle('hidden', !failure);
  els.state.textContent = stateText();
  els.toggle.textContent = t(status && status.paused ? 'monitor.resume' : 'monitor.pause');
  els.toggle.setAttribute('aria-disabled', String(!status));
  els.runNow.setAttribute('aria-disabled', String(!status || status.paused));
  els.runNow.disabled = !!(status && status.paused);

  const companies = (status && status.companies) || [];
  els.summary.textContent = t('monitor.schedule_count', { count: companies.length });
  els.empty.classList.toggle('hidden', companies.length > 0);
  els.scroller.classList.toggle('hidden', companies.length === 0);

  // Update rows in place, so a refresh does not disturb reading or focus.
  while (els.rows.children.length > companies.length) els.rows.lastChild.remove();
  companies.forEach((company, i) => {
    let row = els.rows.children[i];
    if (!row) {
      row = el('tr', {}, el('th', { scope: 'row' }), el('td'), el('td'), el('td'));
      row.firstChild.style.cssText = 'text-align:left;font-weight:normal;';
      els.rows.append(row);
    }
    const cells = [
      company.name,
      company.last_polled_at ? when(company.last_polled_at) : '—',
      nextText(company),
      resultText(company),
    ];
    cells.forEach((value, column) => {
      const cell = row.children[column];
      cell.style.padding = '4px 12px 4px 0';
      if (cell.textContent !== value) cell.textContent = value;
    });
  });
}

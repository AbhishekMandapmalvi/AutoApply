/* PLATFORM SPLIT - #platform-split-root
   Watched companies per platform: supported or not yet, sign-in needed or not
   (TASK-032, SAD sections 6.2 and 8). Counts only, nothing to operate. */
import { t } from './i18n.js';
import { apiJson, subscribe } from './live.js';

const SUMMARY = ['total', 'supported', 'not_yet_supported', 'needs_sign_in'];
const COLUMNS = [
  'platform', 'count', 'supported', 'not_yet_supported', 'needs_sign_in', 'no_sign_in',
];

let els = null;

// data-i18n lets a later locale switch retranslate the static text.
function translated(tag, key, className) {
  const node = document.createElement(tag);
  node.dataset.i18n = key;
  node.textContent = t(key);
  if (className) node.className = className;
  return node;
}

export function init() {
  const root = document.getElementById('platform-split-root');
  if (!root || els) return;

  // Only a report, so it stays folded until wanted.
  const section = document.createElement('details');
  section.className = 'card';
  section.style.marginTop = '20px';
  const summaryLine = document.createElement('summary');
  summaryLine.style.cursor = 'pointer';
  const title = translated('h3', 'reports.title');
  title.id = 'platform-split-title';
  title.style.display = 'inline';
  summaryLine.append(title);

  const error = document.createElement('p');
  error.id = 'platform-split-error';
  error.setAttribute('role', 'status'); // the screen's own region belongs to the watchlist
  error.hidden = true;
  const empty = translated('p', 'reports.empty', 'text-muted');
  empty.id = 'platform-split-empty';
  empty.hidden = true;

  const content = document.createElement('div');
  content.id = 'platform-split-content';
  content.hidden = true;

  const summary = document.createElement('dl');
  summary.style.cssText = 'display:flex;flex-wrap:wrap;gap:8px 32px;margin-bottom:12px';
  const totals = {};
  for (const key of SUMMARY) {
    const group = document.createElement('div');
    totals[key] = document.createElement('dd');
    totals[key].id = `platform-split-${key}`;
    totals[key].style.fontSize = '1.4rem';
    group.append(translated('dt', `reports.summary.${key}`, 'text-muted'), totals[key]);
    summary.append(group);
  }

  const scroller = document.createElement('div');
  scroller.style.overflowX = 'auto';
  const table = document.createElement('table');
  table.className = 'analytics-table';
  table.append(translated('caption', 'reports.caption', 'sr-only'));
  const headRow = table.createTHead().insertRow();
  for (const column of COLUMNS) {
    const th = translated('th', `reports.column.${column}`);
    th.scope = 'col';
    headRow.append(th);
  }
  const body = table.createTBody();
  scroller.append(table);

  const unsorted = document.createElement('p');
  unsorted.id = 'platform-split-unsorted';
  unsorted.className = 'text-muted';
  unsorted.hidden = true;

  content.append(summary, scroller, unsorted);
  section.append(summaryLine, translated('p', 'reports.intro', 'text-muted'), error, empty, content);
  root.append(section);
  els = { error, empty, content, totals, body, unsorted };

  subscribe('watchlist', ['watchlist_updated'], load);
}

function platformRow(row) {
  const tr = document.createElement('tr');
  const name = document.createElement('th');
  name.scope = 'row';
  name.textContent = t(`reports.platform.${row.platform}`);
  tr.append(name);
  const values = [
    row.count, row.supported, row.not_yet_supported, row.needs_sign_in,
    row.count - row.needs_sign_in,
  ];
  for (const value of values) tr.insertCell().textContent = String(value);
  return tr;
}

function render(data) {
  els.empty.hidden = data.total > 0;
  els.content.hidden = data.total === 0;
  for (const key of SUMMARY) els.totals[key].textContent = String(data[key]);
  els.body.replaceChildren(...data.platforms.map(platformRow));
  // Companies being checked, or not monitored because of site rules.
  const unsorted = data.total - data.supported - data.not_yet_supported;
  els.unsorted.hidden = unsorted === 0;
  els.unsorted.textContent = t('reports.unsorted', { count: unsorted });
}

// The last counts stay on screen after a failure.
function showError(failed) {
  els.error.textContent = failed ? t('reports.load_failed') : '';
  els.error.hidden = !failed;
}

export async function load() {
  if (!els) return;
  try {
    render(await apiJson('/api/reports/platform-split'));
    showError(false);
  } catch (e) {
    console.warn('[platform-split] Could not load the report:', e);
    showError(true);
  }
}

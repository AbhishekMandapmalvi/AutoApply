/* POSTINGS - #postings-root (TASK-032, SAD sections 6 and 8).
   Lists open matching postings the owner has not decided on yet. Rows are keyed
   by posting id and updated in place, so refreshes keep keyboard focus. */
import { t, getLocale } from './i18n.js';
import { apiJson, isVisible, subscribe } from './live.js';
import * as filters from './postings-filters.js';

const PAGE = 50;
const MAX_LIMIT = 200;               // SAD section 6: list limit and /seen batch

let root = null;
let list, summary, notice, noticeText, undoBtn, emptyText, moreBtn;
let wanted = PAGE;
let request = 0;                     // drops answers that arrive out of order
let lastCount = null;
let undoId = null;
let newOnly = false;
let newOnlyBox = null;
const freshItems = new Map();        // posting id -> posting, for "new only"
const rows = new Map();              // posting id -> row
const fresh = new Set();             // ids that were new: badge stays this session
const reported = new Set();          // ids already sent to /seen
const busy = new Set();              // ids with an action in flight

function el(tag, className, parent) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (parent) parent.appendChild(node);
  return node;
}

// data-i18n keeps static texts right after a language change.
function label(node, key) {
  node.dataset.i18n = key;
  node.textContent = t(key);
  return node;
}

function button(className, key, parent, onClick) {
  const node = el('button', className, parent);
  node.type = 'button';
  node.addEventListener('click', onClick);
  return key ? label(node, key) : node;
}

function announce(message) {
  const region = document.getElementById('screen-postings-status');
  if (region) region.textContent = message;
}

function showNotice(message, { error = false, undo = null } = {}) {
  undoId = undo;
  noticeText.textContent = message;
  notice.classList.toggle('postings-error', error);
  undoBtn.classList.toggle('hidden', undo === null);
  notice.classList.remove('hidden');
  announce(message);
}

export function init() {
  root = document.getElementById('postings-root');
  if (!root) return;
  filters.init(root, () => {
    wanted = PAGE;
    // The saved filter arrives while another screen is open. Loading then would mark
    // jobs as seen that the owner has not seen; opening the screen loads them.
    if (isVisible('postings')) load();
  });
  summary = el('p', 'postings-summary', root);
  const filter = el('label', 'postings-new-only', root);
  newOnlyBox = el('input', '', filter);
  newOnlyBox.type = 'checkbox';
  newOnlyBox.checked = newOnly;
  newOnlyBox.addEventListener('change', () => { showNewOnly(newOnlyBox.checked); load(); });
  label(el('span', '', filter), 'postings.new_only');
  notice = el('div', 'postings-notice hidden', root);
  noticeText = el('span', '', notice);
  undoBtn = button('btn btn-ghost btn-sm', 'postings.undo', notice, undo);
  emptyText = label(el('p', 'postings-empty hidden', root), 'postings.empty');
  list = el('ul', 'postings-list', root);
  list.tabIndex = -1;
  list.dataset.i18nAriaLabel = 'postings.list_label';
  list.setAttribute('aria-label', t('postings.list_label'));
  moreBtn = button('btn btn-ghost btn-sm postings-more hidden', 'postings.load_more', root, () => {
    wanted += PAGE;
    load();
  });
  subscribe('postings', ['postings_updated'], refresh);
}

export async function load() {
  if (root) await refresh();
}

function scope() {
  return `${filters.matchingOnly() ? 'matching=true&' : ''}decision=none`;
}

// The server sorts: newest publication first.
async function fetchItems(state, count, narrow = filters.query()) {
  const items = [];
  let total = 0;
  for (let offset = 0; offset < count; offset += MAX_LIMIT) {
    const limit = Math.min(MAX_LIMIT, count - offset);
    const page = await apiJson(`/api/postings?${scope()}`
      + `&state=${state}&limit=${limit}&offset=${offset}${narrow}`);
    items.push(...(page.items || []));
    total = page.total || 0;
    if (items.length >= total) break;
  }
  return { items, total };
}

// "New only" keeps what turned up as new this session, although showing it marks
// it seen on the server.
async function fetchList() {
  if (!newOnly) return fetchItems('open', wanted);
  const page = await fetchItems('new', Number.MAX_SAFE_INTEGER, '');
  page.items.forEach(p => freshItems.set(p.id, p));
  let shown = [...freshItems.values()];
  if (filters.isActive()) {          // only the server can tell which of them fit
    const ids = [...freshItems.keys()];
    shown = [];
    for (let i = 0; i < ids.length; i += MAX_LIMIT) {
      const batch = ids.slice(i, i + MAX_LIMIT);
      const found = await fetchItems('open', MAX_LIMIT, `&ids=${batch.join(',')}${filters.query()}`);
      shown.push(...found.items);
    }
  }
  const when = p => Date.parse(p.published_at) || Date.parse(p.first_seen_at) || 0;
  const items = shown.sort((a, b) => when(b) - when(a) || b.id - a.id);
  return { items, total: items.length };
}

/** Show only the postings that are new (the dashboard's link), or all again. */
export function showNewOnly(on = true) {
  newOnly = on;
  if (!on) freshItems.clear();
  if (newOnlyBox) newOnlyBox.checked = on;
}

async function refresh() {
  const mine = ++request;
  let page;
  try {
    page = await fetchList();
  } catch (e) {
    console.warn('[postings] Could not load postings:', e);
    if (mine === request) showNotice(e.message, { error: true });
    return;
  }
  if (mine !== request) return;
  if (notice.classList.contains('postings-error')) notice.classList.add('hidden');
  render(page.items, page.total);
  filters.updateOptions(`${scope()}&state=${newOnly ? 'new' : 'open'}`, page.total);
  markSeen(page.items);
}

function render(items, total) {
  items.forEach(p => { if (p.state === 'new') fresh.add(p.id); });
  const ids = new Set(items.map(p => p.id));
  for (const id of [...rows.keys()]) {
    if (!ids.has(id)) removeRow(id);
  }
  // Only move a row that is out of place: moving a node drops its focus.
  let next = list.firstElementChild;
  items.forEach(posting => {
    let row = rows.get(posting.id);
    if (!row) {
      row = createRow(posting.id);
      rows.set(posting.id, row);
    }
    updateRow(row, posting);
    if (row.node === next) next = next.nextElementSibling;
    else list.insertBefore(row.node, next);
  });

  label(emptyText, filters.isActive() ? 'postings.empty_filtered' : 'postings.empty');
  emptyText.classList.toggle('hidden', items.length > 0);
  moreBtn.classList.toggle('hidden', items.length >= total);
  const count = t('postings.summary', {
    shown: items.length, total, new: items.filter(p => fresh.has(p.id)).length,
  });
  summary.textContent = count;
  summary.classList.toggle('hidden', items.length === 0);
  if (count !== lastCount && notice.classList.contains('hidden')) announce(count);
  lastCount = count;
}

// Focus moves to the neighbouring row instead of falling back to <body>.
function removeRow(id) {
  const row = rows.get(id);
  if (!row) return;
  if (row.node.contains(document.activeElement)) {
    const neighbour = row.node.nextElementSibling || row.node.previousElementSibling;
    const role = document.activeElement.dataset.role;
    const target = neighbour && (neighbour.querySelector(`[data-role="${role}"]:not(.hidden)`)
      || neighbour.querySelector('button'));
    (target || list).focus();
  }
  row.node.remove();
  rows.delete(id);
}

function createRow(id) {
  const node = el('li', 'card postings-item');
  node.dataset.postingId = id;
  const head = el('div', 'postings-head', node);
  const title = el('h3', 'postings-title', head);
  title.id = `postings-title-${id}`;
  const newBadge = el('span', 'postings-badge', head);
  const company = el('p', 'postings-company', node);
  const meta = el('p', 'postings-meta', node);
  const location = el('span', 'postings-location', meta);
  const published = el('span', 'postings-published', meta);
  const score = el('span', 'postings-score', meta);
  const visa = el('span', 'postings-visa hidden', meta);
  const only = el('span', 'postings-visa hidden', meta);
  const limit = el('p', 'alert-warning postings-limit hidden', node);
  limit.id = `postings-limit-${id}`;
  const actions = el('div', 'postings-actions', node);
  const link = el('a', 'btn btn-primary btn-sm postings-apply', actions);
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.dataset.role = 'open';
  link.addEventListener('click', event => {
    // The owner may still go ahead, after being warned.
    if (row.posting.limit_until && !window.confirm(t('postings.confirm_limit', {
      company: row.posting.company_name, when: formatTime(row.posting.limit_until),
    }))) event.preventDefault();
  });
  const row = { node, title, newBadge, company, location, published, score, visa, only, limit, link, posting: null };
  row.applied = button('btn btn-ghost btn-sm', null, actions, () => markApplied(row.posting));
  row.applied.dataset.role = 'applied';
  row.dismiss = button('btn btn-ghost btn-sm', null, actions, () => dismiss(row.posting));
  row.dismiss.dataset.role = 'dismiss';
  return row;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

function webUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
  } catch (e) {
    console.debug('[postings] Not a usable link:', e);
    return null;
  }
}

function formatTime(value) {
  const date = new Date(value || '');
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleString(getLocale(), { dateStyle: 'medium', timeStyle: 'short' });
}

function updateRow(row, p) {
  row.posting = p;
  const names = { title: p.title, company: p.company_name };
  setText(row.title, p.title);
  setText(row.newBadge, t('postings.badge_new'));
  row.newBadge.classList.toggle('hidden', !fresh.has(p.id));
  setText(row.company, p.company_name);
  setText(row.location, p.location || t('postings.location_unknown'));
  const time = formatTime(p.published_at);
  setText(row.published, time ? t('postings.published', { time }) : t('postings.published_unknown'));
  setText(row.score, t('postings.score', { score: p.score }));

  const visa = { refused: t('postings.visa_refused'), offered: t('postings.visa_offered') }[p.sponsorship];
  setText(row.visa, visa || '');
  row.visa.classList.toggle('hidden', !visa);
  const limits = {
    citizen: t('postings.only_citizen'),
    resident: t('postings.only_resident'),
    clearance: t('postings.only_clearance'),
  };
  const only = (p.limited_to || []).map(limit => limits[limit]).filter(Boolean).join('. ');
  setText(row.only, only);
  row.only.classList.toggle('hidden', !only);

  const until = p.limit_until ? formatTime(p.limit_until) : null;
  setText(row.limit, until ? t('postings.limit_reached', { when: until }) : '');
  row.limit.classList.toggle('hidden', !until);
  if (until) row.link.setAttribute('aria-describedby', row.limit.id);
  else row.link.removeAttribute('aria-describedby');

  const href = webUrl(p.apply_url) || webUrl(p.url);
  row.link.classList.toggle('hidden', !href);
  if (href && row.link.getAttribute('href') !== href) row.link.href = href;
  setText(row.link, t('postings.open'));
  setText(row.applied, t('postings.mark_applied'));
  setText(row.dismiss, t('postings.dismiss'));
  // Accessible names start with the visible text and say which posting.
  row.link.setAttribute('aria-label', t('postings.open_label', names));
  row.applied.setAttribute('aria-label', t('postings.mark_applied_label', names));
  row.dismiss.setAttribute('aria-label', t('postings.dismiss_label', names));
}

async function markSeen(items) {
  const ids = items.filter(p => p.state === 'new' && !reported.has(p.id)).map(p => p.id);
  for (let i = 0; i < ids.length; i += MAX_LIMIT) {
    const batch = ids.slice(i, i + MAX_LIMIT);
    batch.forEach(id => reported.add(id));
    try {
      await apiJson('/api/postings/seen', { method: 'POST', body: { ids: batch } });
    } catch (e) {
      console.warn('[postings] Could not mark postings as seen:', e);
      batch.forEach(id => reported.delete(id));
    }
  }
}

// One request per posting at a time; buttons stay enabled so focus is not lost.
async function act(id, run) {
  if (busy.has(id)) return;
  busy.add(id);
  try {
    await run();
  } catch (e) {
    console.warn(`[postings] Action on posting ${id} failed:`, e);
    showNotice(e.message, { error: true });
    return;
  } finally {
    busy.delete(id);
  }
  await refresh();
}

function markApplied(posting) {
  const names = { title: posting.title, company: posting.company_name };
  if (!window.confirm(t('postings.confirm_applied', names))) return;
  act(posting.id, async () => {
    try {
      await apiJson('/api/applications', { method: 'POST', body: { posting_id: posting.id } });
    } catch (e) {
      if (e.code === 'already_applied') refresh();
      throw e;
    }
    removeRow(posting.id);
    freshItems.delete(posting.id);
    showNotice(t('postings.marked_applied', names));
  });
}

function dismiss(posting) {
  act(posting.id, async () => {
    await apiJson(`/api/postings/${posting.id}/dismiss`, { method: 'POST' });
    removeRow(posting.id);
    freshItems.delete(posting.id);
    showNotice(t('postings.dismissed', { title: posting.title, company: posting.company_name }),
      { undo: posting.id });
  });
}

function undo() {
  const id = undoId;
  if (id === null) return;
  act(id, async () => {
    await apiJson(`/api/postings/${id}/restore`, { method: 'POST' });
    list.focus();
    showNotice(t('postings.restored'));
  });
}

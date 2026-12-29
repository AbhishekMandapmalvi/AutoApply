/* SIGN-IN PANEL - #signin-panel-root (SAD-TASK-032 section 13.7)
   One row per account-portal employer: session status and a Sign in button that
   opens the portal in the app's browser. The owner types the password on the
   employer's page; nothing here handles it.
   Rows are updated in place so that focus survives a refresh. */

import { t, getLocale } from './i18n.js';
import { apiJson, onServerEvent, subscribe } from './live.js';

const URL_API = '/api/signin';
const PAGE = 200;
const STATUS_CLASS = { signed_in: 'ok', expired: 'warn', no_session: 'warn', unknown: '' };

const rows = new Map();      // company id -> {li, item, ...elements}
const failures = new Map();  // company id -> {code} from an event, or {message} from a request
const opening = new Set();   // company ids whose portal was opened and not yet signed in
let els = null;
let latest = 0;              // newest list request; older answers are dropped

/** Create an element. `i18n` sets a translated text that follows the locale. */
function el(tag, { i18n, cls, ...attrs } = {}, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (i18n) {
    node.setAttribute('data-i18n', i18n);
    node.textContent = t(i18n);
  }
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
  node.classList.toggle('hidden', !text);
}

function announce(message) {
  const region = document.getElementById('screen-signin-status');
  if (region) region.textContent = message;
}

function errorText(failure) {
  if (!failure) return '';
  return failure.message || t(`common.errors.${failure.code}`);
}

export function init() {
  const root = document.getElementById('signin-panel-root');
  if (!root || els) return;

  const note = el('p', { cls: 'card signin-note', i18n: 'signin.note' });
  const loading = el('p', { cls: 'signin-loading', i18n: 'signin.loading' });
  const loadError = el('p', { cls: 'signin-error' });
  const retry = el('button', { type: 'button', cls: 'btn btn-sm btn-ghost', i18n: 'signin.retry' });
  const failed = el('div', { cls: 'signin-load-error hidden' }, loadError, retry);
  const companies = el('button',
    { type: 'button', cls: 'btn btn-sm btn-ghost', i18n: 'signin.go_to_companies' });
  const empty = el('div', { cls: 'signin-empty hidden' },
    el('p', { i18n: 'signin.empty' }), companies);
  const list = el('ul', { cls: 'signin-list' });
  root.replaceChildren(note, loading, failed, empty, list);
  els = { loading, failed, loadError, empty, list };

  retry.addEventListener('click', async () => {
    await refresh();
    if (failed.classList.contains('hidden')) {
      (list.querySelector('button:not(.hidden), a:not(.hidden)') || companies).focus();
    }
  });
  companies.addEventListener('click', () => {
    const tab = document.querySelector('#navbar a[data-screen="watchlist"]');
    if (!tab) return;
    tab.click();
    tab.focus();
  });

  // Registered before subscribe(), so the error is known when the list is redrawn.
  onServerEvent('signin_updated', onSigninUpdated);
  subscribe('signin', ['signin_updated', 'watchlist_updated'], refresh);
}

export function load() {
  return refresh();
}

/** Keep what a sign-in attempt reported, even while another screen is shown. */
function onSigninUpdated(payload) {
  const id = payload && payload.company_id;
  if (id === undefined || id === null) return;
  if (payload.error) {
    failures.set(id, { code: payload.error });
    opening.delete(id);
  } else if (payload.status === 'signed_in') {
    failures.delete(id);
    opening.delete(id);
  } else {
    return;
  }
  const row = rows.get(id);
  if (!row) return;
  showMessages(row);
  if (payload.error) {
    announce(t('signin.failed', { name: row.item.name, error: errorText(failures.get(id)) }));
  }
}

async function fetchAll() {
  const items = [];
  for (;;) {
    const data = await apiJson(`${URL_API}?limit=${PAGE}&offset=${items.length}`);
    if (!data || !Array.isArray(data.items)) throw new Error(t('common.errors.request_failed'));
    items.push(...data.items);
    if (!data.items.length || items.length >= data.total) return items;
  }
}

async function refresh() {
  if (!els) return;
  const request = ++latest;
  let items;
  try {
    items = await fetchAll();
  } catch (e) {
    if (request !== latest) return;
    console.warn('[signin] Could not load the list:', e);
    els.loading.classList.add('hidden');
    const message = t('signin.load_failed', { error: e.message });
    // Announce once, not on every poll while the server stays unreachable.
    if (els.failed.classList.contains('hidden')) announce(message);
    els.loadError.textContent = message;
    els.failed.classList.remove('hidden');
    return;
  }
  if (request !== latest) return;
  els.loading.classList.add('hidden');
  els.failed.classList.add('hidden');
  render(items);
}

function render(items) {
  const focused = document.activeElement;
  const hadFocus = els.list.contains(focused);
  const ids = new Set(items.map(item => item.company_id));
  for (const [id, row] of rows) {
    if (!ids.has(id)) {
      row.li.remove();
      rows.delete(id);
      failures.delete(id);
      opening.delete(id);
    }
  }
  const changes = [];
  items.forEach((item, index) => {
    let row = rows.get(item.company_id);
    if (!row) {
      row = createRow(item.company_id);
      rows.set(item.company_id, row);
    } else if (row.item.status !== item.status) {
      changes.push(t('signin.status_changed',
        { name: item.name, status: t(`signin.status.${item.status}`) }));
    }
    update(row, item);
    if (els.list.children[index] !== row.li) {
      els.list.insertBefore(row.li, els.list.children[index] || null);
    }
  });
  if (changes.length) announce(changes.join(' '));
  els.empty.classList.toggle('hidden', items.length > 0);
  // Moving, removing or hiding drops the focus: put it back, or somewhere sensible.
  if (hadFocus && document.activeElement !== focused) {
    const row = [...rows.values()].find(r => r.li.contains(focused));
    const target = row && [focused, row.button, row.link]
      .find(node => !node.classList.contains('hidden'));
    (target || els.list.querySelector('button:not(.hidden), a:not(.hidden)')
      || document.querySelector('#navbar a[data-screen="signin"]')).focus();
  }
}

function createRow(id) {
  const titleId = `signin-company-${id}`;
  const title = el('h3', { id: titleId, cls: 'signin-name' });
  const status = el('span', { cls: 'status-badge signin-status' });
  const checked = el('dd', { cls: 'signin-checked' });
  const reason = el('p', { cls: 'signin-reason hidden' });
  const notice = el('p', { cls: 'signin-notice hidden' });
  const error = el('p', { cls: 'signin-error hidden' });
  const button = el('button', {
    type: 'button', cls: 'btn btn-sm btn-primary hidden', i18n: 'signin.sign_in',
    'aria-describedby': titleId,
  });
  const link = el('a', {
    cls: 'signin-link hidden', i18n: 'signin.careers_link', target: '_blank',
    rel: 'noopener noreferrer', 'aria-describedby': titleId,
  });
  const li = el('li', { cls: 'card signin-item', 'data-id': id },
    el('div', { cls: 'signin-head' }, title, status),
    el('dl', { cls: 'signin-details' },
      el('dt', { i18n: 'signin.last_checked' }), checked),
    reason, notice, error,
    el('div', { cls: 'signin-actions' }, button, link));
  const row = { li, title, status, checked, reason, notice, error, button, link, item: null };
  button.addEventListener('click', () => openSignIn(row));
  return row;
}

function update(row, item) {
  row.item = item;
  setText(row.title, item.name);
  setText(row.status, t(`signin.status.${item.status}`));
  row.status.className = `status-badge signin-status ${STATUS_CLASS[item.status] || ''}`.trim();
  setText(row.checked, item.checked_at
    ? new Date(item.checked_at).toLocaleString(getLocale()) : t('signin.never'));

  const available = item.available !== false;
  const url = item.careers_url || '';
  const linked = !available && /^https?:\/\//i.test(url);
  row.button.classList.toggle('hidden', !available);
  row.link.classList.toggle('hidden', !linked);
  if (linked) row.link.setAttribute('href', url);
  else row.link.removeAttribute('href');
  setText(row.reason, available ? '' : item.reason || t('signin.unavailable'));
  if (item.status === 'signed_in') opening.delete(item.company_id);
  showMessages(row);
}

function showMessages(row) {
  const { company_id: id, available } = row.item;
  setText(row.notice, available !== false && opening.has(id) ? t('signin.opening') : '');
  setText(row.error, errorText(failures.get(id)));
}

/** Ask the app to open the portal. aria-disabled (not disabled) keeps the focus. */
async function openSignIn(row) {
  const { button } = row;
  if (button.getAttribute('aria-disabled') === 'true') return;
  button.setAttribute('aria-disabled', 'true');
  const { company_id: id, name } = row.item;
  failures.delete(id);
  opening.add(id);   // an error event may arrive before the answer and take it out again
  showMessages(row);
  try {
    await apiJson(`${URL_API}/${id}/open`, { method: 'POST' });
    if (opening.has(id)) announce(t('signin.opened', { name }));
  } catch (e) {
    console.warn('[signin] Could not open the sign-in page:', e);
    opening.delete(id);
    failures.set(id, e.code && e.status ? { message: e.message } : { code: 'request_failed' });
    showMessages(row);
    announce(t('signin.failed', { name, error: e.message }));
  } finally {
    button.removeAttribute('aria-disabled');
  }
}

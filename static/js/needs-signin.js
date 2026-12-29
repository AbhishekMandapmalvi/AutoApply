/* NEEDS SIGN-IN - #needs-signin-root (SAD-TASK-032 section 13.6)
   Applications waiting for a sign-in, grouped by company, under the apply queue.
   Hidden while nothing waits. Only forms prepared in the app's browser can end up
   here. Rows are updated in place so that focus survives a refresh. */

import { t } from './i18n.js';
import { apiJson, onServerEvent, subscribe } from './live.js';

const PAGE = 200;

const groups = new Map();    // company key -> {section, name, list, error, key}
const rows = new Map();      // item id -> {li, title}
const failures = new Map();  // company id -> {code} from an event, or {message} from a request
let els = null;
let latest = 0;              // newest list request; older answers are dropped
let pending = false;         // one action at a time
let shown = 0;               // items at the last refresh, for announcements
let serial = 0;              // unique heading ids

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
}

function announce(message) {
  const region = document.getElementById('screen-queue-status');
  if (region) region.textContent = message;
}

function button(cls, key, describedBy, onClick) {
  const node = el('button',
    { type: 'button', cls: `btn btn-sm ${cls}`, i18n: key, 'aria-describedby': describedBy });
  node.addEventListener('click', onClick);
  return node;
}

export function init() {
  const root = document.getElementById('needs-signin-root');
  if (!root || els) return;

  const heading = el('h3', { id: 'needs-signin-title', i18n: 'signin.waiting.title' });
  const error = el('p', { cls: 'alert-warning hidden' });
  const list = el('div');
  root.classList.add('hidden');
  root.setAttribute('role', 'region');
  root.setAttribute('aria-labelledby', heading.id);
  root.replaceChildren(heading, error, list);
  els = { root, error, list };

  // Registered before subscribe(), so the error is known when the list is redrawn.
  onServerEvent('signin_updated', onSigninUpdated);
  subscribe('queue', ['queue_updated', 'signin_updated'], load);
}

/** Keep what a sign-in attempt reported, even while another screen is shown. */
function onSigninUpdated(payload) {
  const id = payload && payload.company_id;
  if (id === undefined || id === null) return;
  if (payload.error) failures.set(id, { code: payload.error });
  else if (payload.status === 'signed_in') failures.delete(id);
  else return;
  const group = groups.get(id);
  if (!group) return;
  showFailure(group);
  if (payload.error) announce(`${group.name.textContent}: ${group.error.textContent}`);
}

async function fetchAll() {
  const items = [];
  for (;;) {
    const data = await apiJson(`/api/signin/waiting?limit=${PAGE}&offset=${items.length}`);
    if (!data || !Array.isArray(data.items)) throw new Error(t('common.errors.request_failed'));
    items.push(...data.items);
    if (!data.items.length || items.length >= data.total) return items;
  }
}

export async function load() {
  if (!els) return;
  const request = ++latest;
  let items;
  try {
    items = await fetchAll();
  } catch (e) {
    // Keep what is shown; the queue above reports an unreachable server.
    console.warn('[needs-signin] Could not load the list:', e);
    return;
  }
  if (request !== latest) return;
  render(items);
}

function render(items) {
  const focused = document.activeElement;
  const hadFocus = els.root.contains(focused);

  const byCompany = new Map();
  for (const item of items) {
    const key = item.company_id ?? `name:${item.company}`;
    if (!byCompany.has(key)) byCompany.set(key, []);
    byCompany.get(key).push(item);
  }
  for (const [id, row] of rows) {
    if (!items.some(item => item.id === id)) {
      row.li.remove();
      rows.delete(id);
    }
  }
  for (const [key, group] of groups) {
    if (!byCompany.has(key)) {
      group.section.remove();
      groups.delete(key);
      failures.delete(key);
    }
  }

  [...byCompany].forEach(([key, companyItems], index) => {
    let group = groups.get(key);
    if (!group) {
      group = createGroup(key, companyItems[0].company_id);
      groups.set(key, group);
    }
    setText(group.name, companyItems[0].company);
    companyItems.forEach((item, position) => {
      let row = rows.get(item.id);
      if (!row) {
        row = createRow(item.id);
        rows.set(item.id, row);
      }
      setText(row.title, item.title);
      place(group.list, row.li, position);
    });
    place(els.list, group.section, index);
    showFailure(group);
  });

  els.root.classList.toggle('hidden', !items.length);
  // The queue is not empty while something waits here (see ready-queue.css).
  document.getElementById('screen-queue')?.classList.toggle('needs-signin-waiting', !!items.length);
  if (!items.length) showError('');
  if (items.length && items.length !== shown) {
    announce(t('signin.waiting.announce', { count: items.length }));
  }
  shown = items.length;

  // Moving or removing drops the focus: put it back, or somewhere sensible.
  if (hadFocus && (document.activeElement !== focused || !items.length)) {
    const target = focused.isConnected && items.length ? focused
      : els.list.querySelector('button')
        || document.querySelector('#ready-queue-root button[data-action="open-next"]')
        || document.querySelector('#navbar a[data-screen="queue"]');
    target.focus();
  }
}

function place(parent, node, index) {
  if (parent.children[index] !== node) {
    parent.insertBefore(node, parent.children[index] || null);
  }
}

function createGroup(key, companyId) {
  const nameId = `needs-signin-company-${++serial}`;
  const name = el('h4', { id: nameId });
  const list = el('ul');
  const error = el('p', { cls: 'alert-warning hidden' });
  const section = el('section', { cls: 'card', 'aria-labelledby': nameId }, name, list, error);
  // Without a company there is no portal to open; the items can still be dismissed.
  if (companyId !== null && companyId !== undefined) {
    section.append(el('div', {},
      button('btn-primary', 'signin.waiting.sign_in', nameId,
        () => act(`/api/signin/${companyId}/open`, companyId)),
      ' ',
      button('btn-ghost', 'signin.waiting.resume', nameId,
        () => act(`/api/signin/${companyId}/resume`, companyId))));
  }
  return { key, section, name, list, error };
}

function createRow(id) {
  const titleId = `needs-signin-item-${id}`;
  const title = el('span', { id: titleId });
  const dismiss = button('btn-ghost', 'signin.waiting.dismiss', titleId, () => {
    if (window.confirm(t('ready-queue.confirm.dismiss'))) act(`/api/queue/${id}/dismiss`);
  });
  const li = el('li', { 'data-id': id }, title, ' ', dismiss);
  return { li, title };
}

function showError(text) {
  els.error.textContent = text;
  els.error.classList.toggle('hidden', !text);
}

function showFailure(group) {
  const failure = failures.get(group.key);
  const text = failure ? failure.message || t(`common.errors.${failure.code}`) : '';
  setText(group.error, text);
  group.error.classList.toggle('hidden', !text);
}

async function act(url, companyId) {
  if (pending) return;
  pending = true;
  els.root.setAttribute('aria-busy', 'true');
  showError('');
  if (companyId !== undefined) failures.delete(companyId);
  try {
    await apiJson(url, { method: 'POST' });
  } catch (e) {
    console.warn('[needs-signin] Action failed:', e);
    if (companyId !== undefined) failures.set(companyId, { message: e.message });
    else showError(e.message);
    announce(e.message);
  } finally {
    pending = false;
    els.root.removeAttribute('aria-busy');
  }
  for (const group of groups.values()) showFailure(group);
  await load();
}

/* WATCHLIST - #watchlist-root
   Add, view, edit and remove watched companies (SAD-TASK-032 sections 6 and 8).
   Rows are updated in place so that focus and open edit forms survive a refresh. */

import { t, getLocale } from './i18n.js';
import { apiJson, subscribe } from './live.js';

const URL_API = '/api/watchlist';
const NAME_MAX = 200;
const URL_MAX = 2000;
const PLATFORMS = ['greenhouse', 'ashby', 'lever', 'workday'];
const STATUS_CLASS = {
  resolving: '', supported: 'ok', not_yet_supported: 'warn', not_monitored_rules: 'err',
};

const rows = new Map();   // company id -> {li, company, ...elements}
let els = null;
let loaded = false;       // a list has been shown at least once
let latest = 0;           // newest list request; older answers are dropped

/** Create an element. `i18n` sets a translated text that follows the locale. */
function el(tag, { i18n, text, cls, ...attrs } = {}, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (i18n) {
    node.setAttribute('data-i18n', i18n);
    node.textContent = t(i18n);
  }
  if (text !== undefined) node.textContent = text;
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
  node.classList.toggle('hidden', !text);
}

function announce(message) {
  const region = document.getElementById('screen-watchlist-status');
  if (region) region.textContent = message;
}

function field(id, labelKey, attrs) {
  const input = el('input', { id, cls: 'form-control', autocomplete: 'off', ...attrs });
  const group = el('div', { cls: 'form-group watchlist-field' },
    el('label', { for: id, i18n: labelKey }), input);
  return { group, input };
}

function button(labelKey, cls, type = 'button') {
  return el('button', { type, cls: `btn btn-sm ${cls}`, i18n: labelKey });
}

/** Run one request from a control; a second press while it runs is ignored.
 *  aria-disabled (not disabled) keeps the focus on the button. */
async function whileBusy(control, action) {
  if (control.getAttribute('aria-disabled') === 'true') return;
  control.setAttribute('aria-disabled', 'true');
  try {
    await action();
  } finally {
    control.removeAttribute('aria-disabled');
  }
}

/** Show a failed action next to its control and announce it. */
function showError(node, error) {
  console.warn('[watchlist] Request failed:', error);
  setText(node, error.message);
  announce(error.message);
}

export function init() {
  const root = document.getElementById('watchlist-root');
  if (!root || els) return;

  const name = field('watchlist-add-name', 'watchlist.name_label', { maxlength: NAME_MAX });
  const url = field('watchlist-add-url', 'watchlist.url_label',
    { maxlength: URL_MAX, type: 'url', inputmode: 'url' });
  const submit = button('watchlist.add', 'btn-primary', 'submit');
  const starting = button('watchlist.load_starting', 'btn-ghost');
  const addError = el('p', { id: 'watchlist-add-error', cls: 'watchlist-error hidden' });
  const hint = el('p', { id: 'watchlist-add-hint', cls: 'watchlist-hint', i18n: 'watchlist.add_hint' });
  for (const input of [name.input, url.input]) {
    input.setAttribute('aria-describedby', 'watchlist-add-hint watchlist-add-error');
  }
  const form = el('form', { id: 'watchlist-add', cls: 'card watchlist-add', novalidate: '' },
    el('h3', { i18n: 'watchlist.add_title' }),
    el('div', { cls: 'watchlist-fields' }, name.group, url.group),
    hint, addError,
    el('div', { cls: 'watchlist-actions' }, submit, starting));

  const loading = el('p', { cls: 'watchlist-loading', i18n: 'watchlist.loading' });
  const loadError = el('p', { cls: 'watchlist-error' });
  const retry = button('watchlist.retry', 'btn-ghost');
  const failed = el('div', { cls: 'watchlist-load-error hidden' }, loadError, retry);
  const empty = el('p', { cls: 'watchlist-empty hidden', i18n: 'watchlist.empty' });
  const list = el('ul', { cls: 'watchlist-list' });
  root.replaceChildren(form, loading, failed, empty, list);

  els = {
    name: name.input, url: url.input, addError, loading, failed, loadError, empty, list,
  };

  form.addEventListener('submit', event => {
    event.preventDefault();
    whileBusy(submit, addCompany);
  });
  starting.addEventListener('click', () => whileBusy(starting, loadStarting));
  retry.addEventListener('click', () => whileBusy(retry, async () => {
    await refresh();
    if (failed.classList.contains('hidden')) els.name.focus();
  }));

  subscribe('watchlist', ['watchlist_updated', 'monitor_status'], refresh);
}

export function load() {
  return refresh();
}

async function refresh() {
  if (!els) return;
  const request = ++latest;
  let companies;
  try {
    companies = await apiJson(URL_API);
    if (!Array.isArray(companies)) throw new Error(t('common.errors.request_failed'));
  } catch (e) {
    if (request !== latest) return;
    console.warn('[watchlist] Could not load the list:', e);
    els.loading.classList.add('hidden');
    const message = t('watchlist.load_failed', { error: e.message });
    // Announce once, not on every poll while the server stays unreachable.
    if (els.failed.classList.contains('hidden')) announce(message);
    els.loadError.textContent = message;
    els.failed.classList.remove('hidden');
    return;
  }
  if (request !== latest) return;
  loaded = true;
  els.loading.classList.add('hidden');
  els.failed.classList.add('hidden');
  render(companies);
}

function render(companies) {
  const focused = document.activeElement;
  const hadFocus = els.list.contains(focused);
  const ids = new Set(companies.map(company => company.id));
  for (const [id, row] of rows) {
    if (!ids.has(id)) {
      row.li.remove();
      rows.delete(id);
    }
  }
  companies.forEach((company, index) => {
    let row = rows.get(company.id);
    if (!row) {
      row = createRow(company.id);
      rows.set(company.id, row);
    }
    update(row, company);
    if (els.list.children[index] !== row.li) {
      els.list.insertBefore(row.li, els.list.children[index] || null);
    }
  });
  els.empty.classList.toggle('hidden', !loaded || companies.length > 0);
  // Moving or removing a row drops the focus: put it back, or somewhere sensible.
  if (hadFocus && document.activeElement !== focused) {
    (focused.isConnected ? focused : els.name).focus();
  }
}

function createRow(id) {
  const titleId = `watchlist-company-${id}`;
  const title = el('h3', { id: titleId, cls: 'watchlist-name' });
  const status = el('span', { cls: 'status-badge watchlist-status' });
  const platform = el('dd', { cls: 'watchlist-platform' });
  const link = el('a', { target: '_blank', rel: 'noopener noreferrer' });
  const address = el('span');
  const careers = el('dd', { cls: 'watchlist-url' }, link, address);
  const checked = el('dd', { cls: 'watchlist-checked' });
  const limit = el('dd', { cls: 'watchlist-limit' });
  const reason = el('p', { cls: 'watchlist-reason' });
  const signIn = el('p', { cls: 'watchlist-signin', i18n: 'watchlist.needs_sign_in' });
  const paused = el('p', { cls: 'watchlist-paused', i18n: 'watchlist.paused' });
  const retrying = el('p', { cls: 'watchlist-retry hidden' });
  const boardLink = el('a', {
    target: '_blank', rel: 'noopener noreferrer', i18n: 'watchlist.open_board',
    'aria-describedby': titleId,
  });
  const confirmBoard = button('watchlist.confirm_board', 'btn-primary');
  confirmBoard.setAttribute('aria-describedby', titleId);
  const guess = el('div', { cls: 'watchlist-guess hidden' },
    el('p', { i18n: 'watchlist.guessed' }),
    el('div', { cls: 'watchlist-guess-actions' }, confirmBoard, boardLink));

  const unattendedHint = el('span', {
    id: `${titleId}-unattended-hint`, cls: 'watchlist-hint', i18n: 'watchlist.unattended_later',
  });
  const unattended = el('input', {
    type: 'checkbox', role: 'switch', disabled: '', 'aria-describedby': unattendedHint.id,
  });
  const edit = button('watchlist.edit', 'btn-ghost');
  const remove = button('watchlist.remove', 'btn-ghost');
  for (const control of [edit, remove]) control.setAttribute('aria-describedby', titleId);
  const rowError = el('p', { cls: 'watchlist-error hidden' });

  const name = field(`${titleId}-name`, 'watchlist.name_label', { maxlength: NAME_MAX });
  const url = field(`${titleId}-url`, 'watchlist.url_label',
    { maxlength: URL_MAX, type: 'url', inputmode: 'url' });
  const enabled = el('input', { type: 'checkbox' });
  const limitCount = field(`${titleId}-limit-count`, 'watchlist.limit_count',
    { type: 'number', min: 1, max: 100, step: 1 });
  const limitDays = field(`${titleId}-limit-days`, 'watchlist.limit_days',
    { type: 'number', min: 1, max: 730, step: 1 });
  const save = button('watchlist.save', 'btn-primary', 'submit');
  const cancel = button('watchlist.cancel', 'btn-ghost');
  const form = el('form', {
    cls: 'watchlist-edit hidden', novalidate: '', 'aria-labelledby': titleId,
  },
  el('div', { cls: 'watchlist-fields' }, name.group, url.group),
  el('div', { cls: 'watchlist-fields' }, limitCount.group, limitDays.group),
  el('label', { cls: 'watchlist-check' }, enabled, el('span', { i18n: 'watchlist.monitor_company' })),
  el('div', { cls: 'watchlist-actions' }, save, cancel));

  const actions = el('div', { cls: 'watchlist-actions' }, edit, remove);
  const li = el('li', { cls: 'card watchlist-item', 'data-id': id },
    el('div', { cls: 'watchlist-head' }, title, status),
    el('dl', { cls: 'watchlist-details' },
      el('dt', { i18n: 'watchlist.url_label' }), careers,
      el('dt', { i18n: 'watchlist.last_checked' }), checked),
    reason, retrying, signIn, paused, guess,
    el('details', { cls: 'watchlist-more' },
      el('summary', { i18n: 'watchlist.more', 'aria-describedby': titleId }),
      el('dl', { cls: 'watchlist-details' },
        el('dt', { i18n: 'watchlist.platform_label' }), platform,
        el('dt', { i18n: 'watchlist.limit_label' }), limit),
      el('div', { cls: 'watchlist-unattended' },
        el('label', { cls: 'watchlist-check' }, unattended,
          el('span', { i18n: 'watchlist.unattended' })),
        unattendedHint)),
    rowError, form, actions);

  const row = {
    li, title, status, platform, link, address, checked, reason, signIn, paused, unattended,
    edit, actions, form, save, rowError, retrying, guess, boardLink, confirmBoard, name: name.input, url: url.input, enabled,
    limit, limitCount: limitCount.input, limitDays: limitDays.input,
    company: null, original: null,
  };

  edit.addEventListener('click', () => openEdit(row));
  cancel.addEventListener('click', () => closeEdit(row));
  form.addEventListener('keydown', event => {
    if (event.key === 'Escape') closeEdit(row);
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    whileBusy(save, () => saveEdit(row));
  });
  remove.addEventListener('click', () => whileBusy(remove, () => removeCompany(row)));
  confirmBoard.addEventListener('click',
    () => whileBusy(confirmBoard, () => confirmGuess(row)));
  return row;
}

function update(row, company) {
  row.company = company;
  setText(row.title, company.name);
  setText(row.status, t(`watchlist.status.${company.status}`));
  row.status.className = `status-badge watchlist-status ${STATUS_CLASS[company.status] || ''}`.trim();
  setText(row.platform, PLATFORMS.includes(company.platform)
    ? t(`watchlist.platform.${company.platform}`) : t('watchlist.platform.unknown'));

  const url = company.careers_url || '';
  const isWeb = /^https?:\/\//i.test(url);
  if (isWeb && row.link.getAttribute('href') !== url) row.link.setAttribute('href', url);
  setText(row.link, isWeb ? url : '');
  setText(row.address, isWeb ? '' : url || t('watchlist.no_url'));

  let checked = t('watchlist.never');
  if (company.last_polled_at) {
    checked = new Date(company.last_polled_at).toLocaleString(getLocale());
    if (company.last_poll_ok === false) {
      const code = company.last_error_code || 'request_failed';
      checked = t('watchlist.check_failed', { when: checked, error: t(`common.errors.${code}`) });
    }
  }
  setText(row.checked, checked);
  setText(row.limit, t('watchlist.limit_value',
    { count: company.limit_count, days: company.limit_days }));
  setText(row.reason, company.reason || '');
  setText(row.retrying, company.retry_at ? t('watchlist.retry_at', {
    when: new Date(company.retry_at).toLocaleString(getLocale()),
  }) : '');
  if (company.board_url) row.boardLink.setAttribute('href', company.board_url);
  row.guess.classList.toggle('hidden', !company.board_unconfirmed);
  row.signIn.classList.toggle('hidden', !company.needs_sign_in);
  row.paused.classList.toggle('hidden', company.enabled !== false);
  row.unattended.checked = !!company.unattended_submit;
}

function openEdit(row) {
  // Kept so that only fields the owner changed are sent: a new name or address
  // makes the server look the company up again.
  row.original = {
    name: row.company.name,
    careers_url: row.company.careers_url || '',
    enabled: row.company.enabled !== false,
    limit_count: row.company.limit_count,
    limit_days: row.company.limit_days,
  };
  row.limitCount.value = row.original.limit_count;
  row.limitDays.value = row.original.limit_days;
  row.name.value = row.original.name;
  row.url.value = row.original.careers_url;
  row.enabled.checked = row.original.enabled;
  setText(row.rowError, '');
  row.form.classList.remove('hidden');
  row.actions.classList.add('hidden');
  row.name.focus();
}

function closeEdit(row) {
  setText(row.rowError, '');
  row.form.classList.add('hidden');
  row.actions.classList.remove('hidden');
  row.edit.focus();
}

async function saveEdit(row) {
  const values = {
    name: row.name.value.trim(),
    careers_url: row.url.value.trim(),
    enabled: row.enabled.checked,
    limit_count: Number(row.limitCount.value) || row.original.limit_count,
    limit_days: Number(row.limitDays.value) || row.original.limit_days,
  };
  const changes = Object.fromEntries(
    Object.entries(values).filter(([key, value]) => value !== row.original[key]));
  if (Object.keys(changes).length === 0) {
    closeEdit(row);
    return;
  }
  setText(row.rowError, '');
  let company;
  try {
    company = await apiJson(`${URL_API}/${row.company.id}`, { method: 'PATCH', body: changes });
  } catch (e) {
    showError(row.rowError, e);
    return;
  }
  closeEdit(row);
  announce(t('watchlist.saved', { name: company.name }));
  await refresh();
}

async function confirmGuess(row) {
  const { id, name, board_id: boardId } = row.company;
  setText(row.rowError, '');
  try {
    await apiJson(`${URL_API}/${id}/confirm-board`, {
      method: 'POST', body: { board_id: boardId },
    });
  } catch (e) {
    showError(row.rowError, e);
    await refresh();
    return;
  }
  row.edit.focus();   // the confirm button goes away
  announce(t('watchlist.board_confirmed', { name }));
  await refresh();
}

async function removeCompany(row) {
  const { id, name } = row.company;
  if (!window.confirm(t('watchlist.confirm_remove', { name }))) return;
  setText(row.rowError, '');
  try {
    await apiJson(`${URL_API}/${id}`, { method: 'DELETE' });
  } catch (e) {
    showError(row.rowError, e);
    return;
  }
  const neighbour = row.li.nextElementSibling || row.li.previousElementSibling;
  row.li.remove();
  rows.delete(id);
  const next = neighbour && rows.get(Number(neighbour.dataset.id));
  if (next && next.form.classList.contains('hidden')) next.edit.focus();
  else els.name.focus();
  announce(t('watchlist.removed', { name }));
  await refresh();
}

async function addCompany() {
  const body = {};
  if (els.name.value.trim()) body.name = els.name.value.trim();
  if (els.url.value.trim()) body.careers_url = els.url.value.trim();
  setText(els.addError, '');
  if (!body.name && !body.careers_url) {
    showError(els.addError, new Error(t('common.errors.name_or_url_required')));
    els.name.focus();
    return;
  }
  let company;
  try {
    company = await apiJson(URL_API, { method: 'POST', body });
  } catch (e) {
    showError(els.addError, e);
    return;
  }
  els.name.value = '';
  els.url.value = '';
  els.name.focus();
  announce(t('watchlist.added', { name: company.name }));
  await refresh();
}

async function loadStarting() {
  setText(els.addError, '');
  let result;
  try {
    result = await apiJson(`${URL_API}/load-starting`, { method: 'POST' });
  } catch (e) {
    showError(els.addError, e);
    return;
  }
  announce(t('watchlist.starting_loaded', { added: result.added, skipped: result.skipped }));
  await refresh();
}

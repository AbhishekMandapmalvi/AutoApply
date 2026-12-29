/* POSTINGS FILTERS - the filter panel of the Postings screen (TASK-032, #210).
   The app keeps the filter: only matching jobs that fit it get questions and a place in
   the apply queue (#212). The browser's own copy only avoids a flicker at the start.
   The server lists the choices with counts, so only values that occur are offered. */
import { t, getLocale } from './i18n.js';
import { apiJson } from './live.js';
import { switchScreen } from './navigation.js';

const STORE_KEY = 'autoapply_postings_filters';
const TYPING_PAUSE = 350;
const RETRY_PAUSE = 5000;
const FOLLOWERS = ['needs-answer-root', 'ready-queue-root'];     // screens that use the filter
const LEVELS = ['intern', 'entry', 'senior', 'staff', 'director', 'unstated'];
const EMPTY = {
  scope: 'matching', q: '', country: '', region: '', city: '', level: [], sponsorship: '',
  company_id: '', remote: false,
};

let values = { ...EMPTY };
let changed = () => {};
let fields = {};
let clearBtn = null;
let optionsKey = null;               // query and total the shown choices belong to
let request = 0;
let touched = false;                 // the owner changed something since the page opened
let sending = false;
let unsent = false;
let notices = [];

function load() {
  let saved = null;
  try {
    saved = JSON.parse(localStorage.getItem(STORE_KEY));
  } catch (e) {
    console.debug('[postings] No usable saved filters:', e);
  }
  const result = { ...EMPTY };
  if (!saved || typeof saved !== 'object') return result;
  for (const [name, empty] of Object.entries(EMPTY)) {
    if (typeof saved[name] === typeof empty) result[name] = saved[name];
  }
  result.level = Array.isArray(saved.level) ? LEVELS.filter(v => saved.level.includes(v)) : [];
  if (result.scope !== 'all') result.scope = 'matching';
  return result;
}

function save() {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(values));
  } catch (e) {
    console.debug('[postings] Filters are not kept:', e);
  }
}

/** True if a filter is set. The choice between matching and all jobs is not a filter. */
export function isActive() {
  return Object.keys(EMPTY).some(name => name !== 'scope'
    && String(values[name]) !== String(EMPTY[name]));
}

export function matchingOnly() {
  return values.scope === 'matching';
}

/** The filters as '&name=value...', or '' if none is set. */
export function query() {
  const params = new URLSearchParams();
  for (const name of ['q', 'country', 'region', 'city', 'sponsorship', 'company_id']) {
    if (values[name]) params.set(name, values[name]);
  }
  if (values.level.length) params.set('level', values.level.join(','));
  if (values.remote) params.set('remote', 'true');
  const text = params.toString();
  return text ? `&${text}` : '';
}

function forServer() {
  const { scope, company_id: company, ...rest } = values;
  return { ...rest, company_id: company ? Number(company) : null };
}

/** Give the app the current filter; the last one always arrives. */
async function send() {
  unsent = true;
  if (sending) return;
  sending = true;
  while (unsent) {
    unsent = false;
    try {
      await apiJson('/api/postings/saved-filter', { method: 'PUT', body: forServer() });
    } catch (e) {
      console.warn('[postings] Could not save the filter:', e);
      if (e.code !== 'invalid_filter') setTimeout(send, RETRY_PAUSE);
      break;
    }
  }
  sending = false;
}

/** Take over the filter the app has, or give it the one this browser kept before. */
async function restore() {
  let saved = null;
  try {
    saved = (await apiJson('/api/postings/saved-filter')).filter;
  } catch (e) {
    console.warn('[postings] Could not read the saved filter:', e);
    return;
  }
  if (touched) return;
  if (!saved) {
    if (isActive()) send();
    return;
  }
  const before = query();
  values = { ...values, ...saved, company_id: saved.company_id ? String(saved.company_id) : '' };
  save();
  show();
  if (query() !== before) changed();
}

function commit() {
  touched = true;
  save();
  show();
  send();
  changed();
}

function set(name, value) {
  values.q = fields.q.value;         // typed just before, and not read yet
  values[name] = value;
  if (name === 'country') values.region = '';
  if (name === 'country' || name === 'region') values.city = '';
  if (name === 'scope') {            // only what this screen shows
    save();
    show();
    changed();
    return;
  }
  commit();
}

export function clear() {
  values = { ...EMPTY, level: [], scope: values.scope };
  commit();
  fields.q.focus();
}

/** Put the current values into the controls. */
function show() {
  for (const [name, node] of Object.entries(fields)) {
    if (name === 'level') node.forEach(box => { box.checked = values.level.includes(box.value); });
    else if (name === 'remote') node.checked = values.remote;
    else if (node.value !== values[name]) {
      if (node.tagName === 'SELECT') ensureOption(node, values[name]);
      node.value = values[name];
    }
  }
  const placed = values.country && values.country !== 'unstated';
  fields.region.disabled = !placed;
  fields.city.disabled = !placed;
  clearBtn.classList.toggle('hidden', !isActive());
  notices.forEach(notice => notice.classList.toggle('hidden', !isActive()));
}

function el(tag, className, parent) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (parent) parent.appendChild(node);
  return node;
}

// data-i18n keeps static texts right after a language change.
function text(node, key) {
  node.dataset.i18n = `postings-filters.${key}`;
  node.textContent = t(`postings-filters.${key}`);
  return node;
}

function field(name, key, tag, parent) {
  const group = el('div', 'form-group', parent);
  const label = text(el('label', '', group), key);
  const node = el(tag, 'form-control', group);
  node.id = label.htmlFor = `postings-filter-${name}`;
  node.addEventListener('change', () => { if (values[name] !== node.value) set(name, node.value); });
  fields[name] = node;
  return node;
}

function option(node, value, label) {
  const item = el('option', '', node);
  item.value = value;
  item.textContent = label;
  return item;
}

// A chosen value stays visible although nothing has it any more.
function ensureOption(node, value) {
  if (![...node.options].some(o => o.value === value)) option(node, value, value);
}

function check(parent, key, value, onChange) {
  const label = el('label', 'postings-filter-check', parent);
  const box = el('input', '', label);
  box.type = 'checkbox';
  box.value = value;
  box.addEventListener('change', () => onChange(box.checked));
  text(el('span', '', label), key);
  el('span', 'postings-filter-count', label);
  return box;
}

// Says on the other screens that a filter is on, and leads to it.
function addNotice(rootId) {
  const target = document.getElementById(rootId);
  if (!target) return null;
  const notice = el('div', 'postings-filter-notice hidden');
  text(el('span', '', notice), 'notice');
  const change = text(el('button', 'btn btn-ghost btn-sm', notice), 'change');
  change.type = 'button';
  change.addEventListener('click', () => switchScreen('postings'));
  target.before(notice);
  return notice;
}

export function init(parent, onChange) {
  values = load();
  changed = onChange;
  fields = {};
  optionsKey = null;
  notices = FOLLOWERS.map(addNotice).filter(Boolean);
  const panel = el('section', 'card postings-filters', parent);
  panel.setAttribute('aria-labelledby', 'postings-filters-title');
  const head = el('div', 'postings-filters-head', panel);
  const title = text(el('h3', '', head), 'title');
  title.id = 'postings-filters-title';
  clearBtn = text(el('button', 'btn btn-ghost btn-sm', head), 'clear');
  clearBtn.type = 'button';
  clearBtn.addEventListener('click', clear);

  const grid = el('div', 'postings-filters-grid', panel);
  const role = field('q', 'role', 'input', grid);
  role.type = 'search';
  role.maxLength = 100;
  role.autocomplete = 'off';
  let timer = null;
  role.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => { if (values.q !== role.value) set('q', role.value); }, TYPING_PAUSE);
  });
  field('scope', 'scope', 'select', grid);
  field('country', 'country', 'select', grid);
  field('region', 'region', 'select', grid);
  field('city', 'city', 'select', grid);
  field('sponsorship', 'sponsorship', 'select', grid);
  field('company_id', 'company', 'select', grid);

  const levels = el('fieldset', 'postings-filter-levels', panel);
  text(el('legend', '', levels), 'level');
  fields.level = LEVELS.map(level => check(levels, `level_${level}`, level, on => {
    set('level', LEVELS.filter(v => (v === level ? on : values.level.includes(v))));
  }));
  fields.remote = check(panel, 'remote', 'true', on => set('remote', on));
  text(el('p', 'form-hint', panel), 'hint');
  fillOptions({});
  show();
  restore();
}

function counted(label, count) {
  return count === undefined ? label : t('postings-filters.counted', { label, count });
}

function countryName(code) {
  if (code === 'unstated') return t('postings-filters.not_stated');
  try {
    return new Intl.DisplayNames([getLocale()], { type: 'region' }).of(code) || code;
  } catch (e) {
    console.debug('[postings] No name for country:', e);
    return code;
  }
}

function fill(name, items) {
  const node = fields[name];
  const wanted = JSON.stringify(items);
  if (node.dataset.shown === wanted) return;       // an open list is not rebuilt for nothing
  node.dataset.shown = wanted;
  node.textContent = '';
  items.forEach(([value, label]) => option(node, value, label));
  ensureOption(node, values[name]);
  node.value = values[name];
}

function fillOptions(data) {
  const any = ['', t('postings-filters.any')];
  const list = (items, name) => (items || []).map(i => [String(i.value), counted(name(i), i.count)]);
  fill('scope', [['matching', t('postings-filters.scope_matching')],
    ['all', t('postings-filters.scope_all')]]);
  fill('country', [any, ...list(data.countries, i => countryName(i.value))]);
  fill('region', [any, ...list(data.regions, i => i.value)]);
  fill('city', [any, ...list(data.cities, i => i.value)]);
  fill('company_id', [any, ...list(data.companies, i => i.label)]);
  const said = Object.fromEntries((data.sponsorship || []).map(i => [i.value, i.count]));
  const open = said.offered === undefined ? undefined : said.offered + said.unstated;
  fill('sponsorship', [any,
    ['not_refused', counted(t('postings-filters.sponsorship_not_refused'), open)],
    ['offered', counted(t('postings-filters.sponsorship_offered'), said.offered)],
    ['refused', counted(t('postings-filters.sponsorship_refused'), said.refused)]]);
  const levels = Object.fromEntries((data.levels || []).map(i => [i.value, i.count]));
  const note = (box, count) => {
    box.parentNode.querySelector('.postings-filter-count').textContent =
      count === undefined ? '' : `(${count})`;
  };
  fields.level.forEach(box => note(box, levels[box.value]));
  note(fields.remote, data.remote);
}

/** Read the choices again if the filters, the language or the number of jobs changed. */
export async function updateOptions(base, total) {
  const key = `${base}${query()}#${total}#${getLocale()}`;
  if (key === optionsKey) return;
  const mine = ++request;
  try {
    const data = await apiJson(`/api/postings/filters?${base}${query()}`);
    if (mine !== request) return;
    fillOptions(data || {});
    optionsKey = key;
  } catch (e) {
    // The list itself still works with the choices shown before.
    console.warn('[postings] Could not load the filter choices:', e);
  }
}

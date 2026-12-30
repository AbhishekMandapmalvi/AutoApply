/* POSTINGS FILTERS - the filter panel of the Postings screen (TASK-032, #210).
   The app keeps the filter: only matching jobs that fit it get questions and a place in
   the apply queue (#212). The browser's own copy only avoids a flicker at the start.
   The server lists the choices with counts, so only values that occur are offered. */
import { t, getLocale } from './i18n.js';
import { apiJson } from './live.js';
import { createMultiSelect } from './multi-select.js';
import { switchScreen } from './navigation.js';

const STORE_KEY = 'autoapply_postings_filters';
const RETRY_PAUSE = 5000;
const FOLLOWERS = ['needs-answer-root', 'ready-queue-root'];     // screens that use the filter
const LISTS = ['q', 'country', 'region', 'city', 'company_id'];  // level has its own checkboxes
const LEVELS = ['intern', 'entry', 'senior', 'staff', 'director', 'unstated'];
const LIMITS = ['citizen', 'resident', 'clearance'];              // whom a job is open to only
const EMPTY = {
  scope: 'matching', q: [], country: [], region: [], city: [], level: [], sponsorship: '',
  company_id: [], remote: false, hide: [],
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

// The panel can only hide jobs that refuse sponsorship. Another choice, from an earlier
// version, would go on filtering unseen, so it is dropped.
const offeredHere = sponsorship => (sponsorship === 'not_refused' ? sponsorship : '');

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
    if (LISTS.includes(name)) {
      if (Array.isArray(saved[name])) result[name] = saved[name].filter(v => typeof v === 'string');
    } else if (typeof saved[name] === typeof empty) result[name] = saved[name];
  }
  result.level = Array.isArray(saved.level) ? LEVELS.filter(v => saved.level.includes(v)) : [];
  result.hide = Array.isArray(saved.hide) ? LIMITS.filter(v => saved.hide.includes(v)) : [];
  result.sponsorship = offeredHere(result.sponsorship);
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
  LISTS.forEach(name => values[name].forEach(value => params.append(name, value)));
  if (values.sponsorship) params.set('sponsorship', values.sponsorship);
  if (values.level.length) params.set('level', values.level.join(','));
  if (values.hide.length) params.set('hide', values.hide.join(','));
  if (values.remote) params.set('remote', 'true');
  const text = params.toString();
  return text ? `&${text}` : '';
}

function forServer() {
  const { scope, company_id: companies, ...rest } = values;
  return { ...rest, company_id: companies.map(Number) };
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
  values = {
    ...values,
    ...saved,
    company_id: saved.company_id.map(String),
    sponsorship: offeredHere(saved.sponsorship),
  };
  if (values.sponsorship !== saved.sponsorship) send();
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

// Places are paths: 'US', 'US/Oregon', 'US/Oregon/Portland', 'DE//Berlin'. What lies
// outside the chosen countries and regions goes when they do.
function prune() {
  const country = path => path.split('/')[0];
  const region = path => path.split('/').slice(0, 2).join('/');
  values.region = values.region.filter(path => values.country.includes(country(path)));
  values.city = values.city.filter(path => values.country.includes(country(path))
    && (values.region.includes(region(path))
      || !values.region.some(chosen => country(chosen) === country(path))));
}

function set(name, value) {
  values[name] = value;
  prune();
  if (name === 'scope') {            // only what this screen shows
    save();
    show();
    changed();
    return;
  }
  commit();
}

export function clear() {
  values = { ...EMPTY, scope: values.scope };
  commit();
  fields.q.focus();
}

/** Put the current values into the controls. */
function show() {
  drawRoles();
  ['country', 'region', 'city', 'company_id'].forEach(name => {
    // A place's name depends on how many countries are chosen.
    if (name !== 'company_id') fields[name].rename(placeName, values[name]);
    fields[name].setChosen(values[name]);
  });
  fields.level.forEach(box => { box.checked = values.level.includes(box.value); });
  fields.hide.forEach(box => { box.checked = values.hide.includes(box.value); });
  fields.remote.checked = values.remote;
  fields.sponsorship.checked = values.sponsorship === 'not_refused';
  fields.scope.value = values.scope;
  const placed = values.country.some(code => code !== 'unstated');
  fields.region.setDisabled(!placed);
  fields.city.setDisabled(!placed);
  clearBtn.classList.toggle('hidden', !isActive());
  onText.classList.toggle('hidden', !isActive());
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

function group(name, key, parent) {
  const node = el('div', 'form-group', parent);
  const label = text(el('label', '', node), key);
  label.id = `postings-filter-${name}-label`;
  label.htmlFor = `postings-filter-${name}`;
  return node;
}

function select(name, key, parent) {
  const node = el('select', 'form-control', group(name, key, parent));
  node.id = `postings-filter-${name}`;
  node.addEventListener('change', () => set(name, node.value));
  fields[name] = node;
}

function several(name, key, parent) {
  const control = createMultiSelect({
    id: `postings-filter-${name}`, labelId: `postings-filter-${name}-label`,
    onChange: chosen => set(name, chosen),
  });
  group(name, key, parent).appendChild(control.node);
  fields[name] = control;
}

let panel = null;
let onText = null;           // says on the folded panel that a filter is on
let roleList = null;

/** Role names: Enter, a comma or leaving the field adds what was typed. */
function roles(parent) {
  const box = el('div', 'postings-roles', group('q', 'role', parent));
  roleList = el('span', 'postings-roles-list', box);
  const input = el('input', '', box);
  input.id = 'postings-filter-q';
  input.type = 'text';
  input.maxLength = 100;
  input.autocomplete = 'off';
  input.dataset.i18nPlaceholder = 'postings-filters.role_placeholder';
  input.placeholder = t('postings-filters.role_placeholder');
  const add = () => {
    const typed = input.value.split(',').map(v => v.trim()).filter(Boolean);
    input.value = '';
    const next = [...new Set([...values.q, ...typed])];
    if (next.length !== values.q.length) set('q', next);
  };
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      e.preventDefault();
      add();
    } else if (e.key === 'Backspace' && !input.value && values.q.length) {
      set('q', values.q.slice(0, -1));
    }
  });
  input.addEventListener('input', () => { if (input.value.includes(',')) add(); });
  input.addEventListener('change', add);
  fields.q = input;
}

function drawRoles() {
  const shown = JSON.stringify([values.q, getLocale()]);
  if (roleList.dataset.shown === shown) return;
  roleList.dataset.shown = shown;
  roleList.textContent = '';
  values.q.forEach(role => {
    const tag = el('span', 'tag', roleList);
    el('span', '', tag).textContent = role;
    const remove = el('button', 'postings-role-remove', tag);
    remove.type = 'button';
    remove.textContent = '\u00d7';
    remove.setAttribute('aria-label', t('postings-filters.remove', { name: role }));
    remove.addEventListener('click', () => {
      set('q', values.q.filter(v => v !== role));
      fields.q.focus();
    });
  });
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

/** A row of checkboxes; the values stay in the order of `choices`. */
function checks(name, key, prefix, choices, parent) {
  const row = el('fieldset', `postings-filter-checks postings-filter-${name}`, parent);
  text(el('legend', '', row), key);
  return choices.map(choice => check(row, prefix + choice, choice, on => {
    set(name, choices.filter(v => (v === choice ? on : values[name].includes(v))));
  }));
}

// Says on the other screens that a filter is on, and leads to it.
function addNotice(rootId) {
  const target = document.getElementById(rootId);
  if (!target) return null;
  const notice = el('div', 'postings-filter-notice hidden');
  text(el('span', '', notice), 'notice');
  const change = text(el('button', 'btn btn-ghost btn-sm', notice), 'change');
  change.type = 'button';
  change.addEventListener('click', () => {
    panel.open = true;
    switchScreen('postings');
  });
  target.before(notice);
  return notice;
}

export function init(parent, onChange) {
  values = load();
  changed = onChange;
  fields = {};
  optionsKey = null;
  notices = FOLLOWERS.map(addNotice).filter(Boolean);
  panel = el('details', 'card postings-filters', parent);
  const summary = el('summary', '', panel);
  text(el('h3', '', summary), 'title');
  summary.append(' ');
  onText = text(el('span', 'postings-filter-count hidden', summary), 'on');

  const grid = el('div', 'postings-filters-grid', panel);
  roles(grid);
  select('scope', 'scope', grid);
  several('country', 'country', grid);
  several('region', 'region', grid);
  several('city', 'city', grid);
  several('company_id', 'company', grid);

  fields.level = checks('level', 'level', 'level_', LEVELS, panel);
  fields.hide = checks('hide', 'limits', 'limit_', LIMITS, panel);
  const hiding = fields.hide[0].closest('fieldset');
  fields.sponsorship = check(hiding, 'no_sponsorship', 'no_sponsorship',
    on => set('sponsorship', on ? 'not_refused' : ''));
  hiding.querySelector('legend').after(fields.sponsorship.parentNode);
  fields.remote = check(panel, 'remote', 'true', on => set('remote', on));
  text(el('p', 'form-hint', panel), 'hint');
  // Last, so that nothing above it moves when it appears.
  clearBtn = text(el('button', 'btn btn-ghost btn-sm postings-filters-clear', panel), 'clear');
  clearBtn.type = 'button';
  clearBtn.addEventListener('click', clear);
  fillOptions({});
  show();
  restore();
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

/** 'United States', 'Oregon', 'Portland, Oregon'; with several countries chosen, a region
 *  also says which it is in, as does a city without a region. */
function placeName(path) {
  const [country, region, city] = path.split('/');
  if (region === undefined) return countryName(country);
  const where = values.country.length > 1 ? `, ${countryName(country)}` : '';
  if (city === undefined) return `${region}${where}`;
  return region ? `${city}, ${region}` : `${city}${where}`;
}

function fill(name, items) {
  const node = fields[name];
  const wanted = JSON.stringify(items);
  if (node.dataset.shown === wanted) return;       // an open list is not rebuilt for nothing
  node.dataset.shown = wanted;
  node.textContent = '';
  items.forEach(([value, label]) => {
    const item = el('option', '', node);
    item.value = value;
    item.textContent = label;
  });
  node.value = values[name];
}

function fillOptions(data) {
  const list = (items, name) => (items || []).map(i => (
    { value: String(i.value), label: name(i), count: i.count }));
  fill('scope', [['matching', t('postings-filters.scope_matching')],
    ['all', t('postings-filters.scope_all')]]);
  fields.country.setItems(list(data.countries, i => placeName(i.value)));
  fields.region.setItems(list(data.regions, i => placeName(i.value)));
  fields.city.setItems(list(data.cities, i => placeName(i.value)));
  fields.company_id.setItems(list(data.companies, i => i.label));
  const said = Object.fromEntries((data.sponsorship || []).map(i => [i.value, i.count]));
  const levels = Object.fromEntries((data.levels || []).map(i => [i.value, i.count]));
  const note = (box, count) => {
    box.parentNode.querySelector('.postings-filter-count').textContent =
      count === undefined ? '' : `(${count})`;
  };
  fields.level.forEach(box => note(box, levels[box.value]));
  const limits = Object.fromEntries((data.limits || []).map(i => [i.value, i.count]));
  fields.hide.forEach(box => note(box, limits[box.value]));
  note(fields.sponsorship, said.refused);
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

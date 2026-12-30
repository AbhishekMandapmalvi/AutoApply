/* READY QUEUE - #ready-queue-root (#161, FR-032-075)
   Lists the apply queue: the open application, those ready to open, those that
   need attention and recent results. The server is the only source of truth:
   every action is followed by a refetch. Rows are updated in place so that
   keyboard focus survives refreshes. */
import { t, getLocale } from './i18n.js';
import { apiJson, subscribe } from './live.js';
import * as sheet from './answer-sheet.js';
import * as liveView from './live-view.js';
import * as helperView from './helper-view.js';
import * as referrals from './referrals.js';

const WAITING_STATES = ['preparing', 'ready', 'submitted', 'prepared', 'failed', 'unknown'];
const LIMIT = 200;
const APPLIED_SHOWN = 10;

// Section -> the states it lists, in screen order.
const SECTIONS = [
  { name: 'current', states: ['preparing', 'ready', 'submitted'] },
  { name: 'prepared', states: ['prepared'], held: false },
  { name: 'held', states: ['prepared'], held: true },
  { name: 'attention', states: ['failed', 'unknown'] },
  { name: 'applied', states: ['applied'] },
];

// Buttons per state (SAD section 3 says which transitions are allowed).
const ACTIONS = {
  prepared: ['open', 'referral', 'dismiss'],
  preparing: [],
  ready: ['submitted', 'release', 'applied', 'not_applied', 'dismiss'],
  submitted: ['applied', 'not_applied', 'unsure'],
  unknown: ['applied', 'not_applied', 'retry', 'dismiss'],
  failed: ['retry', 'applied', 'dismiss'],
  applied: ['evidence'],
};
const OUTCOMES = { applied: 'applied', not_applied: 'failed', unsure: 'unknown' };

let root = null;
let sequence = 0;               // drops answers that arrive after a newer request
let pending = false;            // one action at a time
let known = null;               // id -> state at the last refresh, for announcements
let loadFailed = false;
let shown = [];                 // the items of the last refresh
const openEvidence = new Map(); // id -> panel element

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function translated(tag, className, key) {
  const node = el(tag, className, t(key));
  node.dataset.i18n = key;
  return node;
}

function button(className, action, key) {
  const node = translated('button', `btn btn-sm ${className}`, key);
  node.type = 'button';
  node.dataset.action = action;
  return node;
}

function announce(text) {
  const status = document.getElementById('screen-queue-status');
  if (status) status.textContent = text;
}

function showError(text) {
  const box = root.querySelector('.ready-queue-error');
  box.textContent = text;
  box.classList.toggle('hidden', !text);
  if (text) announce(text);
}

export function init() {
  root = document.getElementById('ready-queue-root');
  if (!root) return;

  const toolbar = el('div', 'ready-queue-toolbar');
  toolbar.append(
    button('btn-primary', 'open-next', 'ready-queue.open_next'),
    button('btn-ghost', 'refresh', 'ready-queue.check_new'),
  );
  const label = el('label', 'ready-queue-auto');
  const auto = el('input');
  auto.type = 'checkbox';
  auto.checked = true;
  auto.id = 'ready-queue-auto';
  label.append(auto, translated('span', '', 'ready-queue.auto_advance'));
  toolbar.append(label);

  const error = el('p', 'ready-queue-error alert-warning hidden');
  root.replaceChildren(toolbar, error,
    sheet.init({ announce, showError, reload: load, methodChanged }), liveView.init({ showError }),
    helperView.init({
      announce, showError, applied: afterApplied,
      ask: (id, open) => { sheet.remember(id, open ? 'ask' : null); load(); },
      own: item => runOwn('own', item),
    }), referrals.init({ announce, showError, reload: load }));

  for (const { name } of SECTIONS) {
    const section = el('section', 'ready-queue-section hidden');
    section.dataset.section = name;
    const heading = translated('h3', 'ready-queue-heading', `ready-queue.section.${name}`);
    heading.id = `ready-queue-heading-${name}`;
    section.setAttribute('aria-labelledby', heading.id);
    section.append(heading, el('ul', 'ready-queue-list'), el('p', 'ready-queue-more hidden'));
    root.append(section);
  }
  root.append(translated('p', 'ready-queue-empty hidden', 'ready-queue.empty'));

  root.addEventListener('click', onClick);
  subscribe('queue', ['queue_updated'], load);
}

/** Choosing the helper before it is there shows how to add it. */
async function methodChanged(method) {
  if (method !== 'helper') helperView.close();
  else if (!(await helperView.installed())) await helperView.explain(null);
}

async function runOwn(action, item) {
  pending = true;
  try {
    await sheet.run(action, item);
  } finally {
    pending = false;
  }
}

/** The helper saw the confirmation: show it briefly, then open the next form if wanted. */
async function afterApplied(stillOpen, wait) {
  await load();
  if (!root.querySelector('#ready-queue-auto').checked) return;
  await new Promise(done => setTimeout(done, wait));
  const next = shown.find(item => item.state === 'prepared' && !item.hold && !waits(item) && sheet.helper(item));
  if (next && stillOpen()) await helperView.open(next);
}

export async function load() {
  if (!root) return;
  const mine = ++sequence;
  let waiting;
  let applied = { items: [] };
  try {
    await sheet.loadMethod();
    const query = WAITING_STATES.map(s => `state=${s}`).join('&');
    waiting = await apiJson(`/api/queue?${query}&limit=${LIMIT}`);
    if (waiting.counts && waiting.counts.applied > 0) {
      applied = await apiJson(`/api/queue?state=applied&limit=${APPLIED_SHOWN}`);
    }
  } catch (e) {
    if (mine !== sequence) return;
    loadFailed = true;
    showError(e.message);
    return;
  }
  if (mine !== sequence) return;
  referrals.load();
  if (loadFailed) {
    loadFailed = false;
    showError('');
  }
  const items = [...(waiting.items || []), ...(applied.items || [])];
  shown = items;
  announceChanges(items);
  render(items, waiting.counts || {});
}

function announceChanges(items) {
  if (known) {
    const messages = items
      .filter(item => known.get(item.id) !== item.state
        && ['ready', 'applied', 'failed', 'unknown'].includes(item.state))
      .map(item => t(`ready-queue.announce.${item.state}`,
        { title: item.title, company: item.company }));
    if (messages.length) announce(messages.join(' '));
  }
  known = new Map(items.map(item => [item.id, item.state]));
}

/** Someone was asked for a referral: the panel above the queue shows this job. */
function waits(item) {
  return item.state === 'prepared' && !!item.referral && item.referral.state === 'waiting';
}

function render(items, counts) {
  const focus = rememberFocus();
  const askedCount = items.filter(waits).length;
  const heldCount = items.filter(item => item.state === 'prepared' && item.hold && !waits(item)).length;
  for (const { name, states, held } of SECTIONS) {
    const section = root.querySelector(`[data-section="${name}"]`);
    const list = section.querySelector('ul');
    const wanted = items.filter(item => states.includes(item.state) && !waits(item)
      && (held === undefined || !!item.hold === held));
    const rows = new Map([...list.children].map(row => [Number(row.dataset.id), row]));
    wanted.forEach((item, index) => {
      const row = rows.get(item.id) || newRow(item.id);
      rows.delete(item.id);
      fillRow(row, item);
      if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
    });
    rows.forEach(row => row.remove());
    section.classList.toggle('hidden', !wanted.length);

    let total = states.reduce((sum, state) => sum + (counts[state] || 0), 0);
    if (held !== undefined) total = held ? heldCount : total - heldCount - askedCount;
    const more = section.querySelector('.ready-queue-more');
    more.textContent = t('ready-queue.more', { shown: wanted.length, total });
    more.classList.toggle('hidden', total <= wanted.length);
  }
  for (const id of [...openEvidence.keys()]) {
    if (!items.some(item => item.id === id)) closeEvidence(id);
  }
  sheet.prune(items);
  root.querySelector('.ready-queue-empty').classList.toggle('hidden', items.length > 0);
  restoreFocus(focus);
  liveView.show(items.find(liveView.isOpen) || null);      // last: it may scroll
}

function newRow(id) {
  const row = el('li', 'ready-queue-item card');
  row.dataset.id = id;
  row.tabIndex = -1;   // focus target when the focused button disappears
  return row;
}

function fillRow(row, item) {
  const signature = JSON.stringify([getLocale(), item, sheet.signature(item)]);
  if (row.dataset.signature === signature) return;
  row.dataset.signature = signature;
  row.dataset.state = item.state;

  const titleId = `ready-queue-title-${item.id}`;
  const title = el('h4', 'ready-queue-title', item.title);
  title.id = titleId;
  row.setAttribute('aria-labelledby', titleId);
  const meta = el('p', 'ready-queue-meta');
  meta.append(
    el('span', 'ready-queue-company', item.company),
    translated('span', `ready-queue-state ready-queue-state-${item.state}`,
      // A held item is not "Ready".
      `ready-queue.state.${item.hold && item.state === 'prepared' ? 'held' : item.state}`),
  );
  const parts = [title, meta, ...fitParts(item), ...referralParts(item)];

  if (item.state === 'ready') parts.push(translated('p', '', 'ready-queue.hint_ready'));
  if (item.state === 'submitted') parts.push(translated('p', '', 'ready-queue.hint_submitted'));
  if (item.reason) parts.push(el('p', 'ready-queue-reason', item.reason));
  if (item.human_check) {
    parts.push(el('p', 'ready-queue-reason',
      t('ready-queue.human_check', { name: item.human_check })));
  }
  if (item.hold) {
    const hold = { ...item.hold, company: item.company, when: day(item.hold.until) };
    parts.push(el('p', 'ready-queue-reason',
      t(`ready-queue.limit.${item.hold.reached ? 'reached' : 'ranked'}`, hold)));
  }
  if (item.limit_override) {
    parts.push(translated('p', 'ready-queue-reason', 'ready-queue.limit.overridden'));
  }
  if (item.limit_statement) {
    parts.push(translated('p', '', 'ready-queue.limit.stated'),
      el('blockquote', 'ready-queue-statement', item.limit_statement));
  }
  if (item.unfilled && item.unfilled.length) {
    const fields = el('ul', 'ready-queue-unfilled');
    fields.append(...item.unfilled.map(f => el('li', '', f.label || f.field_name)));
    parts.push(translated('p', '', 'ready-queue.unfilled'), fields);
  }

  const actions = el('div', 'ready-queue-actions');
  for (const [action, key, primary] of sheet.actions(item, ownActions(item))) {
    const node = button(primary ? 'btn-primary' : 'btn-ghost', action, key);
    // Several rows have the same button text; name the job for screen readers.
    node.setAttribute('aria-describedby', titleId);
    if (action === 'evidence') node.setAttribute('aria-expanded', String(openEvidence.has(item.id)));
    actions.append(node);
  }
  parts.push(actions);
  const link = item.hold ? null : safeLink(item.apply_url, 'ready-queue.posting_link');
  if (link) actions.append(link);
  parts.push(...sheet.parts(item));
  if (openEvidence.has(item.id)) parts.push(openEvidence.get(item.id));
  row.replaceChildren(...parts);
}

function ownActions(item) {
  const list = ACTIONS[item.state] || [];
  if (item.state !== 'prepared' || !item.referral) return list;
  // It was asked about already; a referral can be taken back.
  return list.flatMap(action => (action !== 'referral' ? [action]
    : item.referral.state === 'referred' ? ['drop-referral'] : []));
}

/** How well the job fits, with the reasons (#256). */
function fitParts(item) {
  const fit = item.fit;
  if (!fit) return [];
  const line = el('p', `ready-queue-fit ready-queue-fit-${fit.level}`);
  line.append(el('strong', '', t(`ready-queue.fit.${fit.level}`, { score: fit.score })));
  const reasons = [];
  const say = (key, values) => reasons.push(t(`ready-queue.fit.${key}`, values));
  if (fit.years_asked) {
    say(`years_${fit.years_of}`, { asked: fit.years_asked, have: fit.years_have });
  }
  if (fit.sponsorship !== 'unstated') say(`sponsorship_${fit.sponsorship}`);
  if (fit.have.length) say('have', { skills: fit.have.join(', ') });
  if (fit.missing.length) say('missing', { skills: fit.missing.join(', ') });
  if (fit.age_days !== null) {
    say(fit.age_days < 1 ? 'today' : fit.age_days === 1 ? 'yesterday' : 'age', { days: fit.age_days });
  }
  line.append(` ${reasons.join(' ')}`);
  return [line];
}

function referralParts(item) {
  const referral = item.state === 'prepared' ? item.referral : null;
  if (!referral || referral.state === 'waiting') return [];
  if (referral.state === 'open') return [translated('p', 'ready-queue-fit', 'referrals.row.open')];
  const by = { name: referral.by || t('referrals.someone') };
  return [['link', referral.link], ['name', referral.name_agreed]].filter(([, on]) => on)
    .map(([kind]) => el('p', 'ready-queue-referral', t(`referrals.row.${kind}`, by)));
}

function day(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value : date.toLocaleString(getLocale(), { dateStyle: 'medium', timeStyle: 'short' });
}

function safeLink(url, key) {
  if (!/^https?:\/\//i.test(url || '')) return null;
  const link = translated('a', 'ready-queue-link', key);
  link.href = url;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.dataset.action = 'link';
  return link;
}

function rememberFocus() {
  const active = document.activeElement;
  if (!active || !root.contains(active)) return null;
  const row = active.closest('.ready-queue-item');
  return row ? { node: active, id: row.dataset.id, action: active.dataset.action } : null;
}

function restoreFocus(focus) {
  if (!focus || document.activeElement === focus.node) return;
  // An open answer sheet is moved, not rebuilt: keep the very same control.
  if (focus.node.isConnected) return focus.node.focus();
  const row = root.querySelector(`.ready-queue-item[data-id="${focus.id}"]`);
  const same = row && focus.action && row.querySelector(`[data-action="${focus.action}"]`);
  (same || row || root.querySelector('[data-action="open-next"]')).focus();
}

async function onClick(event) {
  const control = event.target.closest('button[data-action]');
  if (!control) return;
  const action = control.dataset.action;
  const row = control.closest('.ready-queue-item');
  const id = row ? Number(row.dataset.id) : null;

  if (action === 'evidence') return toggleEvidence(row, id, control);
  if (action === 'screenshot') return showScreenshot(control);
  if (action.startsWith('sheet-')) return;      // handled by the sheet itself
  if (pending) return;

  if (sheet.OWN_ACTIONS.has(action)) {
    await runOwn(action, shown.find(item => item.id === id));
    return;
  }
  const inPage = shown.filter(item => item.state === 'prepared' && !item.hold && !waits(item)
    && sheet.helper(item));
  if (action === 'helper' || (action === 'open-next' && inPage.length)) {
    const item = action === 'helper' ? inPage.find(entry => entry.id === id) : inPage[0];
    if (!item) return;
    pending = true;
    showError('');
    try {
      await helperView.open(item);
    } finally {
      pending = false;
    }
    return;
  }
  if (action === 'open' || action === 'open-next') {
    // "Open next" takes the best fit the app window applies to and no limit holds.
    const prepared = shown.filter(item => item.state === 'prepared' && !item.hold && !waits(item));
    const next = action === 'open'
      ? prepared.find(item => item.id === id) : prepared.find(sheet.appBrowser);
    if (action === 'open-next' && !next && prepared.length) {
      showError(t('ready-queue.sheet.only_own'));
      return;
    }
    if (next && !(await sheet.explain())) return;
  }

  const autoAdvance = { auto_advance: root.querySelector('#ready-queue-auto').checked };
  let url = `/api/queue/${id}/${action}`;
  let body;
  if (action === 'open-next') {
    url = '/api/queue/open-next';
    body = autoAdvance;
  } else if (action === 'refresh') {
    url = '/api/queue/refresh';
  } else if (action === 'open') {
    body = autoAdvance;
  } else if (action in OUTCOMES) {
    // 'applied' cannot be undone.
    if (action === 'applied' && !window.confirm(t('ready-queue.confirm.applied'))) return;
    url = `/api/queue/${id}/outcome`;
    body = { outcome: OUTCOMES[action] };
  } else if (action === 'override-limit') {
    const item = shown.find(entry => entry.id === id);
    if (!window.confirm(t('ready-queue.confirm.override_limit',
      { ...item.hold, company: item.company, when: day(item.hold.until) }))) return;
    body = { confirm: true };
  } else if (action === 'drop-referral') {
    if (!window.confirm(t('referrals.drop_confirm'))) return;
    url = `/api/referrals/${shown.find(entry => entry.id === id).referral.id}/end`;
    body = { reason: 'without' };
  } else if (action === 'retry') {
    if (row.dataset.state === 'unknown' && !window.confirm(t('ready-queue.confirm.retry'))) return;
  } else if (action === 'dismiss') {
    if (!window.confirm(t('ready-queue.confirm.dismiss'))) return;
  }

  pending = true;
  root.setAttribute('aria-busy', 'true');
  showError('');
  let done = false;
  try {
    const result = await apiJson(url, { method: 'POST', body });
    done = true;
    if (action === 'refresh') {
      announce(t('ready-queue.announce.added', { count: (result && result.added) || 0 }));
    }
  } catch (e) {
    showError(e.message);
  } finally {
    pending = false;
    root.removeAttribute('aria-busy');
  }
  await load();
  if (action === 'referral' && done) await referrals.show(id);
}

function closeEvidence(id) {
  const panel = openEvidence.get(id);
  if (!panel) return;
  panel.querySelectorAll('img').forEach(img => URL.revokeObjectURL(img.src));
  panel.remove();
  openEvidence.delete(id);
}

async function toggleEvidence(row, id, control) {
  if (openEvidence.has(id)) {
    closeEvidence(id);
    control.setAttribute('aria-expanded', 'false');
    return;
  }
  const panel = el('div', 'ready-queue-evidence');
  openEvidence.set(id, panel);
  control.setAttribute('aria-expanded', 'true');
  row.append(panel);
  try {
    const data = await apiJson(`/api/queue/${id}/evidence`);
    const items = data.items || [];
    if (!items.length) panel.append(translated('p', '', 'ready-queue.evidence.none'));
    panel.append(...items.map(item => evidenceEntry(id, item)));
  } catch (e) {
    closeEvidence(id);
    control.setAttribute('aria-expanded', 'false');
    showError(e.message);
  }
}

function evidenceEntry(itemId, evidence) {
  const entry = el('div', 'ready-queue-evidence-entry');
  entry.append(translated('p', 'ready-queue-evidence-kind',
    `ready-queue.evidence.${evidence.kind}`));
  if (evidence.confirmation_text) {
    entry.append(el('blockquote', '', evidence.confirmation_text));
  }
  if (evidence.note) entry.append(el('p', '', evidence.note));
  const when = new Date(evidence.captured_at);
  if (!Number.isNaN(when.getTime())) {
    entry.append(el('p', 'ready-queue-meta', when.toLocaleString(getLocale())));
  }
  const link = safeLink(evidence.url, 'ready-queue.evidence.page_link');
  if (link) entry.append(link);
  if (evidence.has_screenshot) {
    const show = button('btn-ghost', 'screenshot', 'ready-queue.evidence.show_screenshot');
    show.dataset.url = `/api/queue/${itemId}/evidence/${evidence.id}/screenshot`;
    entry.append(show);
  }
  return entry;
}

// The image needs the API token, so it is fetched and shown as a blob URL.
async function showScreenshot(control) {
  if (control.dataset.loaded) return;
  control.dataset.loaded = 'true';
  try {
    const res = await fetch(control.dataset.url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const image = el('img', 'ready-queue-screenshot');
    image.alt = t('ready-queue.evidence.screenshot_alt');
    image.src = URL.createObjectURL(await res.blob());
    control.after(image);
  } catch (e) {
    console.warn('[ready-queue] Could not load the screenshot:', e);
    delete control.dataset.loaded;
    showError(t('common.errors.request_failed'));
  }
}

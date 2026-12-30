/* HELPER on the Apply page (#254). The employer's real form sits in a frame of this page;
   the AutoApply browser extension fills it in, in the owner's own browser. This module
   asks the server what goes where and passes that on. Only the owner presses Submit. */
import { t } from './i18n.js';
import { apiJson } from './live.js';

const LOAD_WAIT = 30000;
const REPLY_WAIT = 90000;
const ROUNDS = 3;                // an answer can reveal further questions
const SHOW_DONE = 2500;

let box;
let host = null;                 // {announce, showError, ask, applied, own}
let session = null;              // the form that is open
let calls = 0;
const waiting = new Map();       // call number -> resolve
let pong = null;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(key, primary, run) {
  const node = el('button', `btn btn-sm ${primary ? 'btn-primary' : 'btn-ghost'}`, t(key));
  node.type = 'button';
  node.addEventListener('click', run);
  return node;
}

export function init(callbacks) {
  host = callbacks;
  box = el('section', 'helper-view hidden');
  box.setAttribute('aria-labelledby', 'helper-view-title');
  window.addEventListener('message', onMessage);
  return box;
}

// -- the extension ----------------------------------------------------------------

function post(message) {
  window.postMessage({ ...message, autoapply: 'page' }, location.origin);
}

/** Whether the extension answers on this page. */
export function installed() {
  return new Promise(resolve => {
    const timer = setTimeout(() => { pong = null; resolve(false); }, 800);
    pong = () => { clearTimeout(timer); pong = null; resolve(true); };
    post({ type: 'ping' });
  });
}

/** Ask the form's side to do something. Rejects when it cannot. */
function call(mine, type, data = {}) {
  return new Promise((resolve, reject) => {
    const number = ++calls;
    const timer = setTimeout(() => { waiting.delete(number); reject(new Error('no reply')); }, REPLY_WAIT);
    waiting.set(number, reply => {
      clearTimeout(timer);
      if (mine !== session) reject(new Error('closed'));
      else if (reply.error) reject(new Error(reply.error));
      else resolve(reply);
    });
    post({ ...data, type, call: number, frame: mine.frame, url: mine.url });
  });
}

function onMessage(event) {
  // The form's own page could post messages here too: only this window counts.
  if (event.source !== window || event.origin !== location.origin) return;
  const message = event.data;
  if (!message || message.autoapply !== 'helper') return;
  if (message.type === 'pong') {
    if (pong) pong();
  } else if (message.type === 'reply') {
    const done = waiting.get(message.call);
    waiting.delete(message.call);
    if (done) done(message);
  } else if (session) {
    if (message.type === 'hello') onForm(session, message);
    else if (message.type === 'sent') onSent(session, message);
    else if (message.type === 'refused') onRefused(session, message);
    else if (message.type === 'gone') onGone(session, message);
  }
}

// -- the panel ---------------------------------------------------------------------

function heading(text) {
  const node = el('h3', 'live-view-title', text);
  node.id = 'helper-view-title';
  node.tabIndex = -1;
  return node;
}

function say(key, data) {
  const text = t(`ready-queue.helper.${key}`, data);
  if (session.status.textContent !== text) session.status.textContent = text;
}

export function close() {
  if (session) clearTimeout(session.timer);
  session = null;
  box.replaceChildren();
  box.classList.add('hidden');
}

/** How to add the extension. item: the application the owner wanted to open, if any. */
export async function explain(item) {
  close();
  let folder = '';
  try {
    ({ folder } = await apiJson('/api/helper'));
  } catch (e) {
    host.showError(e.message);
    return;
  }
  const steps = el('ol', 'helper-view-steps');
  for (const key of ['step_page', 'step_mode', 'step_load', 'step_reload']) {
    const step = el('li', '', t(`ready-queue.helper.${key}`));
    if (key === 'step_load') step.append(el('code', 'helper-view-folder', folder));
    steps.append(step);
  }
  const bar = el('div', 'live-view-buttons');
  bar.append(button('ready-queue.helper.copy_folder', true, async () => {
    try {
      await navigator.clipboard.writeText(folder);
      host.announce(t('ready-queue.sheet.copied'));
    } catch (e) {
      console.warn('[helper] Clipboard refused:', e.name);
      host.showError(t('ready-queue.sheet.copy_failed'));
    }
  }));
  if (item) bar.append(ownTab(item));
  bar.append(button('ready-queue.helper.close', false, close));
  const title = heading(t('ready-queue.helper.install'));
  box.replaceChildren(title, el('p', 'live-view-help', t('ready-queue.helper.install_why')), steps, bar);
  box.classList.remove('hidden');
  title.focus();
}

function ownTab(item) {
  return button('ready-queue.sheet.apply_own', false, () => { close(); host.own(item); });
}

export async function open(item) {
  if (session && session.sent && !session.done
    && !window.confirm(t('ready-queue.helper.leave'))) return;
  if (!(await installed())) return explain(item);
  let start;
  try {
    start = await apiJson(`/api/queue/${item.id}/helper/start`, { method: 'POST' });
  } catch (e) {
    host.showError(e.message);
    return;
  }
  close();
  const title = heading(t('ready-queue.live.title', { title: item.title, company: item.company }));
  const status = el('p', 'helper-view-status');
  status.setAttribute('role', 'status');
  const left = el('ul', 'helper-view-left');
  const frame = el('iframe', 'helper-view-frame');
  frame.title = t('ready-queue.helper.frame', { title: item.title, company: item.company });
  // The employer's page may do all it needs except take this page away.
  frame.setAttribute('sandbox',
    'allow-scripts allow-same-origin allow-forms allow-modals allow-popups '
    + 'allow-popups-to-escape-sandbox allow-storage-access-by-user-activation');
  frame.src = start.url;
  const bar = el('div', 'live-view-buttons');
  bar.append(ownTab(item), button('ready-queue.helper.close', false, close));
  session = { item, resume: start.resume, status, left, fields: new Map(), values: [],
    sent: false, done: false, timer: null, frame: null, url: null };
  say('loading');
  const mine = session;
  mine.timer = setTimeout(() => { if (mine === session) say('not_here'); }, LOAD_WAIT);
  box.replaceChildren(title, status, left, bar, frame);
  box.classList.remove('hidden');
  box.scrollIntoView({ block: 'start' });
  title.focus({ preventScroll: true });
}

// -- filling in ----------------------------------------------------------------------

async function onForm(mine, message) {
  clearTimeout(mine.timer);
  if (mine.sent) return;                         // the owner is already past this
  Object.assign(mine, { frame: message.frame, url: message.url });
  mine.fields.clear();
  say('filling');
  try {
    await fillIn(mine);
  } catch (e) {
    console.warn('[helper] The form was not filled in:', e.message);
    if (mine === session) say('failed');
  }
}

async function resumeFile(mine) {
  const answer = await fetch('/api/resume/file');
  if (!answer.ok) throw new Error(`resume: HTTP ${answer.status}`);
  const blob = await answer.blob();
  const data = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1] || '');
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
  return { name: mine.resume, type: blob.type, data };
}

async function fillIn(mine) {
  const url = path => `/api/queue/${mine.item.id}/helper/${path}`;
  const all = [];
  const left = new Map();
  const keep = [];
  let file = null;
  for (let round = 0; round < ROUNDS; round++) {
    const { fields } = await call(mine, 'scan');
    if (!fields.length) break;
    fields.forEach(field => mine.fields.set(field.id, field));
    const plan = await apiJson(url('answers'), { method: 'POST', body: { url: mine.url, fields } });
    plan.left.forEach(field => left.set(field.id, field.label));
    keep.push(...plan.keep);
    if (plan.actions.some(a => a.do === 'resume')) file = await resumeFile(mine);
    await call(mine, 'fill', { actions: plan.actions.filter(a => a.do !== 'place'), file });
    all.push(...plan.actions);
    for (const action of plan.actions.filter(a => a.do === 'place')) {
      if (!(await choosePlace(mine, url('place'), action))) {
        left.set(action.id, mine.fields.get(action.id).label);
      }
    }
  }
  await call(mine, 'watch', { keep });
  let result = await call(mine, 'check');
  if (result.wrong.length) {                     // once more, then it is the owner's
    const again = all.filter(a => a.do !== 'place' && result.wrong.includes(a.id));
    await call(mine, 'fill', { actions: again, file });
    result = await call(mine, 'check');
  }
  result.wrong.forEach(id => left.set(id, mine.fields.get(id).label));
  if (mine.sent) return;
  mine.left.replaceChildren(...[...left.values()].map(label => el('li', '', label)));
  say(left.size ? 'filled_left' : 'filled', { count: result.filled, left: left.size });
}

async function choosePlace(mine, url, action) {
  for (const term of action.terms) {
    const { labels } = await call(mine, 'look', { id: action.id, term });
    if (!labels.length) continue;
    const { label } = await apiJson(url, { method: 'POST',
      body: { field: mine.fields.get(action.id), labels: labels.slice(0, 100) } });
    if (label) {
      await call(mine, 'pick', { id: action.id, label });
      return true;
    }
  }
  await call(mine, 'pick', { id: action.id, label: null });
  return false;
}

// -- after the owner pressed Submit -----------------------------------------------------

function onSent(mine, message) {
  if (mine.done) return;
  mine.sent = true;
  mine.values = message.values || [];
  host.ask(mine.item.id, true);                  // asked even if this page is closed now
  mine.left.replaceChildren();
  say('sent');
}

/** The site said no, for example because it suspects spam. That is no application. */
function onRefused(mine, message) {
  if (mine.done || !mine.sent) return;
  mine.sent = false;
  host.ask(mine.item.id, false);
  say('refused');
  mine.left.replaceChildren(el('li', '', String(message.text || '')));
}

async function onGone(mine, message) {
  clearTimeout(mine.timer);
  if (mine.done) return;
  if (!mine.sent && !/\/confirmation\/?(\?|$)/.test(message.url)) {
    say('no_form');
    return;
  }
  const typed = mine.values.filter(v => mine.fields.has(v.id))
    .map(v => ({ field: mine.fields.get(v.id), value: v.value }));
  try {
    const { applied } = await apiJson(`/api/queue/${mine.item.id}/helper/finished`,
      { method: 'POST', body: { url: message.url, text: message.text, typed,
        confirmed: message.confirmed === true } });
    if (!applied || mine.done) {
      if (!mine.done && mine === session) say('unsure');
      return;
    }
  } catch (e) {
    if (!mine.done) host.showError(e.message);
    return;
  }
  mine.done = true;
  host.ask(mine.item.id, false);
  if (mine === session) say('applied');
  host.announce(t('ready-queue.announce.applied',
    { title: mine.item.title, company: mine.item.company }));
  await host.applied(() => mine === session, SHOW_DONE);
}

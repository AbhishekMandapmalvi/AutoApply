/* ANSWER SHEET (#203): apply in the owner's own browser.
   Used by ready-queue.js: the per-platform setting, the answers to copy, and the
   question asked afterwards. The app cannot see that browser, so nothing is
   recorded unless the owner says so. Sensitive values are kept out of the page
   until revealed. An answer typed here is kept for the company's other jobs (#236). */
import { t } from './i18n.js';
import { apiJson } from './live.js';
import { buildControl } from './needs-answer.js';

const ASKED_KEY = 'autoapply_own_browser_asked';
const MASK = '••••••••';
const WITH_OWN = new Set(['prepared', 'ready', 'failed', 'unknown']);
const NAMES = { greenhouse: 'Greenhouse', lever: 'Lever', ashby: 'Ashby', workday: 'Workday' };

let methods = new Map();         // platform -> {method, app_available, explained}
let settings = null;
let shownSettings = '';
let host = null;                 // {announce, showError, reload}
const sheets = new Map();        // item id -> panel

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

function button(action, key, primary) {
  const node = translated('button', `btn btn-sm ${primary ? 'btn-primary' : 'btn-ghost'}`, key);
  node.type = 'button';
  node.dataset.action = action;
  return node;
}

const name = platform => NAMES[platform] || platform;

// -- "did you apply?" -------------------------------------------------------

function asked() {
  try {
    return JSON.parse(localStorage.getItem(ASKED_KEY)) || {};
  } catch (e) {
    console.debug('[answer-sheet] Nothing remembered:', e);
    return {};
  }
}

/** state: 'ask' | 'later' | null (forget). */
function remember(id, state) {
  const all = asked();
  if (state) all[id] = state;
  else delete all[id];
  try {
    localStorage.setItem(ASKED_KEY, JSON.stringify(all));
  } catch (e) {
    console.debug('[answer-sheet] Could not remember the question:', e);
  }
}

// -- per-platform setting ---------------------------------------------------

export function init(callbacks) {
  host = callbacks;
  settings = el('details', 'apply-methods hidden');
  return settings;
}

export async function loadMethods() {
  try {
    const data = await apiJson('/api/apply-methods');
    setMethods((data && data.platforms) || []);
  } catch (e) {
    console.warn('[answer-sheet] Could not load the apply settings:', e);
  }
}

function setMethods(list) {
  methods = new Map(list.map(entry => [entry.platform, entry]));
  const signature = JSON.stringify([list, document.documentElement.lang]);
  if (signature === shownSettings) return;
  shownSettings = signature;
  const focused = settings.contains(document.activeElement) && document.activeElement.id;
  const hint = translated('p', 'apply-methods-hint', 'ready-queue.sheet.settings_hint');
  const rows = list.map(entry => {
    const label = el('label', 'apply-methods-row');
    const select = el('select', 'form-control');
    select.id = `apply-method-${entry.platform}`;
    for (const value of ['own_browser', 'app_browser']) {
      // The app can only fill forms of platforms it has a preparer for.
      if (value === 'app_browser' && !entry.app_available && entry.method !== value) continue;
      const option = translated('option', '', `ready-queue.sheet.method.${value}`);
      option.value = value;
      select.append(option);
    }
    select.value = entry.method;
    select.addEventListener('change', () => changeMethod(entry.platform, select));
    label.append(el('span', '', name(entry.platform)), select);
    return label;
  });
  settings.replaceChildren(
    translated('summary', '', 'ready-queue.sheet.settings'), hint, ...rows);
  settings.classList.toggle('hidden', !list.length);
  if (focused) document.getElementById(focused)?.focus();
}

/** Show the risk of the app's browser once per platform. False: the owner declined. */
export async function explain(platform) {
  const entry = methods.get(platform);
  if (!entry || entry.explained) return true;
  if (!window.confirm(t('ready-queue.sheet.risk', { platform: name(platform) }))) return false;
  try {
    await apiJson(`/api/apply-methods/${platform}/explained`, { method: 'POST' });
  } catch (e) {
    host.showError(e.message);
    return false;
  }
  entry.explained = true;
  return true;
}

async function changeMethod(platform, select) {
  const previous = methods.get(platform).method;
  if (select.value === 'app_browser' && !(await explain(platform))) {
    select.value = previous;
    return;
  }
  host.showError('');
  try {
    await apiJson(`/api/apply-methods/${platform}`,
      { method: 'PUT', body: { method: select.value } });
  } catch (e) {
    select.value = previous;
    host.showError(e.message);
  }
  await host.reload();
}

// -- queue rows -------------------------------------------------------------

/** True when this item's own button is the app window's "Open". */
export function appBrowser(item) {
  if (item.employer_hosted) return false;
  const entry = methods.get(item.platform);
  return !entry || (entry.method === 'app_browser' && entry.app_available);
}

/** The row's buttons, as [action, translation key, primary]. */
export function actions(item, plain) {
  const entry = methods.get(item.platform);
  const list = plain.map(a => [a, `ready-queue.action.${a}`, a === 'open' || a === 'submitted']);
  // Held by the company's limit: no way to the form until the owner overrides it.
  if (item.hold) {
    return [['override-limit', 'ready-queue.action.override_limit', false],
      ...list.filter(([action]) => action !== 'open')];
  }
  if (!WITH_OWN.has(item.state) || (!entry && !item.employer_hosted)) return list;
  const own = item.employer_hosted || entry.method === 'own_browser';
  const appAvailable = !item.employer_hosted && entry.app_available;
  const extra = [
    ['own', 'ready-queue.sheet.apply_own',
      item.own_browser_suggested || (own && item.state === 'prepared')],
    ['sheet', 'ready-queue.sheet.show', false],
  ];
  const open = list.findIndex(([action]) => action === 'open');
  if (open < 0) return [...list, ...extra];
  const app = appAvailable
    ? [['open', own ? 'ready-queue.sheet.open_app' : 'ready-queue.action.open', !own]]
    : [];
  list.splice(open, 1, ...(own ? [...extra, ...app] : [...app, ...extra]));
  return list;
}

/** Everything outside the item that changes how its row looks. */
export function signature(item) {
  return [methods.get(item.platform), asked()[item.id], sheets.has(item.id)];
}

/** The question and the open sheet of a row. */
export function parts(item) {
  const nodes = [];
  if (item.employer_hosted && WITH_OWN.has(item.state)) {
    nodes.push(translated('p', 'answer-sheet-note', 'ready-queue.sheet.employer_hosted'));
  }
  if (item.own_browser_suggested) {
    nodes.push(translated('p', 'answer-sheet-note', 'ready-queue.sheet.try_own'));
  }
  const state = WITH_OWN.has(item.state) && asked()[item.id];
  if (state) {
    const box = el('div', 'answer-sheet-ask');
    box.setAttribute('role', 'group');
    const question = translated('p', '', `ready-queue.sheet.${state === 'ask' ? 'asking' : 'not_said'}`);
    question.id = `answer-sheet-ask-${item.id}`;
    box.setAttribute('aria-labelledby', question.id);
    box.append(question, button('did-apply', 'ready-queue.sheet.yes_applied', true),
      button('did-not', 'ready-queue.sheet.not_applied', false));
    if (state === 'ask') box.append(button('later', 'ready-queue.sheet.later', false));
    nodes.push(box);
  }
  if (sheets.has(item.id)) nodes.push(sheets.get(item.id));
  return nodes;
}

export const OWN_ACTIONS = new Set(['own', 'sheet', 'did-apply', 'did-not', 'later']);

export async function run(action, item) {
  host.showError('');
  try {
    if (action === 'own') {
      // It may already have been sent: a second time needs a yes.
      if (item.state === 'unknown' && !window.confirm(t('ready-queue.confirm.retry'))) return;
      await apiJson(`/api/queue/${item.id}/answer-sheet/open`, { method: 'POST' });
      remember(item.id, 'ask');
      await openSheet(item.id);
    } else if (action === 'sheet') {
      if (sheets.has(item.id)) closeSheet(item.id);
      else await openSheet(item.id);
    } else if (action === 'did-apply') {
      if (!window.confirm(t('ready-queue.confirm.applied'))) return;
      await apiJson(`/api/queue/${item.id}/answer-sheet/applied`, { method: 'POST' });
      remember(item.id, null);
      closeSheet(item.id);
      host.announce(t('ready-queue.sheet.recorded', { title: item.title, company: item.company }));
    } else if (action === 'did-not') {
      remember(item.id, null);
      closeSheet(item.id);
      host.announce(t('ready-queue.sheet.nothing_recorded'));
    } else {
      remember(item.id, 'later');
      closeSheet(item.id);
    }
  } catch (e) {
    host.showError(e.message);
  }
  await host.reload();
}

/** Forget sheets and questions of items that are gone. */
export function prune(items) {
  const ids = new Set(items.map(item => item.id));
  [...sheets.keys()].filter(id => !ids.has(id)).forEach(closeSheet);
}

function closeSheet(id) {
  sheets.get(id)?.remove();
  sheets.delete(id);
}

// -- the sheet --------------------------------------------------------------

async function openSheet(id) {
  const data = await apiJson(`/api/queue/${id}/answer-sheet`);
  closeSheet(id);
  sheets.set(id, render(id, data));
}

function render(id, data) {
  const panel = el('section', 'answer-sheet');
  const heading = translated('h5', 'answer-sheet-title', 'ready-queue.sheet.title');
  heading.id = `answer-sheet-title-${id}`;
  panel.setAttribute('aria-labelledby', heading.id);
  panel.append(heading);
  if (!data.questions_known) {
    panel.append(translated('p', 'answer-sheet-note', 'ready-queue.sheet.unknown_questions'));
  }

  const resume = el('div', 'answer-sheet-entry');
  resume.append(translated('p', 'answer-sheet-label', 'ready-queue.sheet.resume'));
  if (data.resume) {
    const path = el('p', 'answer-sheet-value', data.resume.path);
    path.id = `answer-sheet-resume-${id}`;
    const show = button('sheet-folder', 'ready-queue.sheet.show_folder');
    show.addEventListener('click', showFolder);
    resume.append(path, copyButton(data.resume.path, path.id), show);
  } else {
    resume.append(translated('p', 'answer-sheet-missing', 'ready-queue.sheet.no_resume'));
  }
  panel.append(resume);

  const list = el('ul', 'answer-sheet-list');
  list.append(...(data.entries || []).map((entry, i) => entryRow(id, entry, i)));
  panel.append(list);
  if (!data.questions_known) panel.append(otherAnswer(id, list));

  if ((data.legal_texts || []).length) {
    panel.append(translated('h6', 'answer-sheet-title', 'ready-queue.sheet.legal'));
    for (const legal of data.legal_texts) {
      const box = el('div', 'answer-sheet-entry');
      box.append(el('p', 'answer-sheet-legal', legal.text), approval(legal.status));
      panel.append(box);
    }
  }
  return panel;
}

function approval(status) {
  return translated('p', `answer-sheet-approval answer-sheet-approval-${status}`,
    `ready-queue.sheet.approval.${status}`);
}

/** Send one answer; the saved entry, or null after showing why it failed. */
async function save(id, body, announced) {
  host.showError('');
  try {
    const entry = await apiJson(`/api/queue/${id}/answer-sheet/answer`, { method: 'POST', body });
    host.announce(t(announced));
    return entry;
  } catch (e) {
    host.showError(e.message);
    return null;
  }
}

function answerForm(id, entry, index, row) {
  const control = buildControl({ ...entry, question: entry.label }, `answer-sheet-input-${id}-${index}`);
  const form = el('form', 'answer-sheet-form');
  form.noValidate = true;
  const submit = button('sheet-save', 'ready-queue.sheet.save');
  submit.type = 'submit';
  form.append(control.node, submit);
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const value = control.read();
    if (value === undefined) {
      host.showError(t('needs-answer.enter_answer'));
      return;
    }
    const saved = await save(id, { field_name: entry.field_name, value }, 'ready-queue.sheet.saved');
    if (!saved) return;
    const next = entryRow(id, saved, index);
    row.replaceWith(next);
    next.querySelector('button')?.focus();
  });
  return form;
}

/** For a form that could not be read: a question copied from it, and its answer. */
function otherAnswer(id, list) {
  const field = (key, type) => {
    const label = translated('label', '', key);
    const input = el(type, 'form-control');
    input.id = label.htmlFor = `answer-sheet-${key.split('.').pop()}-${id}`;
    input.maxLength = 10000;
    return [label, input];
  };
  const [questionLabel, question] = field('ready-queue.sheet.other_question', 'input');
  const [answerLabel, answer] = field('ready-queue.sheet.other_answer', 'textarea');
  const submit = button('sheet-save', 'ready-queue.sheet.save');
  submit.type = 'submit';
  const form = el('form', 'answer-sheet-form');
  form.noValidate = true;
  form.append(translated('p', 'answer-sheet-label', 'ready-queue.sheet.other'),
    questionLabel, question, answerLabel, answer, submit);
  form.addEventListener('submit', async e => {
    e.preventDefault();
    if (!question.value.trim() || !answer.value.trim()) {
      host.showError(t('needs-answer.enter_answer'));
      return;
    }
    const saved = await save(id, { question: question.value, value: answer.value },
      'ready-queue.sheet.saved');
    if (!saved) return;
    list.append(entryRow(id, saved, list.children.length));
    question.value = answer.value = '';
    question.focus();
  });
  return form;
}

function entryRow(id, entry, index) {
  const row = el('li', 'answer-sheet-entry');
  const label = el('p', 'answer-sheet-label', entry.label);
  label.id = `answer-sheet-${id}-${index}`;
  row.append(label);
  if (entry.required) {
    row.append(translated('span', 'answer-sheet-required', 'ready-queue.sheet.required'));
  }
  if (entry.approval) row.append(el('p', 'answer-sheet-legal', entry.text), approval(entry.approval));
  if (!entry.answered) {
    if (entry.required) row.classList.add('answer-sheet-unanswered');
    row.append(translated('p', 'answer-sheet-missing', entry.required
      ? 'ready-queue.sheet.unanswered_required' : 'ready-queue.sheet.unanswered'));
    if (entry.field_name) {
      label.remove();               // the control has its own
      row.append(answerForm(id, entry, index, row));
    }
    return row;
  }
  const value = el('p', 'answer-sheet-value', entry.sensitive ? MASK : entry.value);
  row.append(value, copyButton(entry.value, label.id));
  if (entry.sensitive) {
    const reveal = button('sheet-reveal', 'ready-queue.sheet.reveal');
    reveal.setAttribute('aria-pressed', 'false');
    reveal.setAttribute('aria-describedby', label.id);
    reveal.addEventListener('click', () => {
      const show = reveal.getAttribute('aria-pressed') === 'false';
      value.textContent = show ? entry.value : MASK;
      reveal.setAttribute('aria-pressed', String(show));
    });
    row.append(reveal);
  }
  return row;
}

function copyButton(text, describedBy) {
  const node = button('sheet-copy', 'ready-queue.sheet.copy');
  node.setAttribute('aria-describedby', describedBy);
  node.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(text);
      host.announce(t('ready-queue.sheet.copied'));
    } catch (e) {
      console.warn('[answer-sheet] Clipboard refused:', e.name);
      host.showError(t('ready-queue.sheet.copy_failed'));
    }
  });
  return node;
}

async function showFolder() {
  try {
    await apiJson('/api/answer-sheet/resume/show', { method: 'POST' });
  } catch (e) {
    host.showError(e.message);
  }
}

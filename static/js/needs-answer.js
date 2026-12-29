/* NEEDS ANSWER - #needs-answer-root (SAD-TASK-032 sections 6.2 and 8)
   One row per unanswered question. Rows are updated in place, so typed text and
   focus survive the periodic refresh. */

import { t } from './i18n.js';
import { apiJson, subscribe } from './live.js';

const LIMIT = 200;
const CONTROLS = 'input, select, textarea';
const rows = new Map();   // question_key -> row
let els = null;
let nextId = 0;

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

/** An element translated now and again when the locale changes. */
function tr(tag, key, attrs = {}) {
  const node = el(tag, { ...attrs, 'data-i18n': key });
  node.textContent = t(key);
  return node;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

function show(node, visible) {
  node.classList.toggle('hidden', !visible);
}

function announce(message) {
  const region = document.getElementById('screen-needs-answer-status');
  if (region) region.textContent = message;
  setText(els.notice, message);
}

function displayValue(value) {
  if (Array.isArray(value)) return value.join(', ');
  if (typeof value === 'boolean') return t(value ? 'needs-answer.yes' : 'needs-answer.no');
  return String(value);
}

/* ── Answer control, by field type ─────────────────────────────── */

/** Each returns {node, read(): value or undefined, selected(): labels, restore(labels)}. */
function buildControl(item, id) {
  return item.field_type === 'multi_select' ? checkboxGroup(item, id) : singleControl(item, id);
}

function checkboxGroup(item, id) {
  const boxes = item.options.map((o, i) => {
    const input = el('input', { type: 'checkbox', id: `${id}-${i}`, value: o.value });
    return { input, label: o.label, node: el('label', { class: 'needs-answer-check' }, input, ' ' + o.label) };
  });
  const checked = () => boxes.filter(b => b.input.checked);
  return {
    node: el('fieldset', { class: 'needs-answer-options' },
      el('legend', {}, item.question), ...boxes.map(b => b.node)),
    read: () => (checked().length ? checked().map(b => b.input.value) : undefined),
    selected: () => checked().map(b => b.label),
    restore: labels => boxes.forEach(b => { b.input.checked = labels.includes(b.label); }),
  };
}

function inputFor(item, id) {
  const type = item.field_type;
  const attrs = { id, class: 'form-control' };
  if (type === 'single_select' || type === 'boolean') {
    const select = el('select', attrs, tr('option', 'needs-answer.choose', { value: '' }));
    if (type === 'boolean') {
      select.append(tr('option', 'needs-answer.yes', { value: 'true' }),
        tr('option', 'needs-answer.no', { value: 'false' }));
    } else {
      item.options.forEach(o => select.append(el('option', { value: o.value }, o.label)));
    }
    return select;
  }
  if (type === 'long_text') return el('textarea', { ...attrs, rows: '4', maxlength: '10000' });
  if (type === 'number') return el('input', { ...attrs, type: 'number', step: 'any' });
  return el('input', { ...attrs, type: type === 'date' ? 'date' : 'text', maxlength: '10000' });
}

function singleControl(item, id) {
  const input = inputFor(item, id);
  const isSelect = input.tagName === 'SELECT';
  return {
    node: el('div', { class: 'form-group' },
      el('label', { for: id, class: 'needs-answer-question' }, item.question), input),
    read: () => {
      if (!input.value.trim()) return undefined;
      return item.field_type === 'boolean' ? input.value === 'true' : input.value;
    },
    selected: () => (isSelect && input.value ? [input.selectedOptions[0].textContent] : [input.value]),
    restore: labels => {
      if (!isSelect) { input.value = labels[0] ?? ''; return; }
      const match = [...input.options].find(o => labels.includes(o.textContent));
      input.value = match ? match.value : '';
    },
  };
}

/* ── Rows ──────────────────────────────────────────────────────── */

function createRow(key) {
  const id = `needs-answer-${++nextId}`;
  const row = { key, id, item: null, control: null, signature: '', busy: false };
  row.meta = el('p', { class: 'needs-answer-meta', id: `${id}-meta` });
  row.summary = tr('summary', 'needs-answer.show_postings');
  row.postings = el('ul');
  row.details = el('details', { class: 'needs-answer-postings' }, row.summary, row.postings);

  row.suggestionText = el('p', { id: `${id}-suggestion` });
  row.accept = tr('button', 'needs-answer.accept', { type: 'button', class: 'btn btn-sm' });
  row.reject = tr('button', 'needs-answer.reject', { type: 'button', class: 'btn btn-ghost btn-sm' });
  [row.accept, row.reject].forEach(b => b.setAttribute('aria-describedby', `${id}-suggestion ${id}-question`));
  row.suggestion = el('div', { class: 'needs-answer-suggestion hidden' },
    row.suggestionText, el('div', { class: 'needs-answer-buttons' }, row.accept, row.reject));

  row.holder = el('div');
  row.scopeBox = el('input', { type: 'checkbox', id: `${id}-scope` });
  row.scopeText = el('span');
  row.scope = el('label', { class: 'needs-answer-check' }, row.scopeBox, ' ', row.scopeText);
  // Legal questions are answered for one named company at a time.
  row.companySelect = el('select', { id: `${id}-company`, class: 'form-control' });
  row.companyPick = el('div', { class: 'form-group hidden' },
    tr('label', 'needs-answer.company_label', { for: `${id}-company` }), row.companySelect);
  row.error = el('p', { class: 'needs-answer-error hidden', id: `${id}-error` });
  row.save = tr('button', 'needs-answer.save', { type: 'submit', class: 'btn btn-sm' });
  row.cannot = tr('p', 'needs-answer.cannot_store', { class: 'needs-answer-meta hidden' });
  row.title = el('p', { class: 'needs-answer-question hidden' });
  // The question text for the suggestion buttons (the visible one is the control label).
  row.spoken = el('span', { class: 'sr-only', id: `${id}-question` });
  row.form = el('form', { novalidate: '' }, row.holder, row.scope, row.companyPick, row.error, row.save);
  row.node = el('li', { class: 'card needs-answer-item' },
    row.spoken, row.title, row.meta, row.suggestion, row.form, row.cannot, row.details);

  row.form.addEventListener('submit', e => { e.preventDefault(); submit(row); });
  row.accept.addEventListener('click', () => decide(row, true));
  row.reject.addEventListener('click', () => decide(row, false));
  return row;
}

/** (Re)build the answer control when the question or its options change. */
function updateControl(row, item, answerable) {
  const signature = JSON.stringify([item.question, item.field_type, item.options]);
  if (signature === row.signature) return;
  const kept = row.control ? row.control.selected() : null;
  const hadFocus = row.holder.contains(document.activeElement);
  row.control = answerable ? buildControl(item, row.id) : null;
  row.signature = signature;
  row.holder.replaceChildren(...(row.control ? [row.control.node] : []));
  if (!row.control) return;
  if (kept) row.control.restore(kept);
  row.control.node.querySelectorAll(CONTROLS).forEach(
    node => node.setAttribute('aria-describedby', `${row.id}-meta ${row.id}-error`));
  if (hadFocus) row.control.node.querySelector(CONTROLS).focus();
}

function updatePostings(row, item) {
  const lines = item.postings.map(p => `${p.company_name}: ${p.title}`);
  if (row.postings.textContent !== lines.join('')) {
    row.postings.replaceChildren(...lines.map(line => el('li', {}, line)));
  }
  // "Only for this company" is offered when one company asks the question.
  const companies = [...new Set(item.postings.map(p => p.company_name))];
  const legal = item.category === 'legal';
  show(row.scope, !legal && companies.length === 1);
  if (row.company !== companies[0]) row.scopeBox.checked = false;
  row.company = companies[0];
  setText(row.scopeText, t('needs-answer.only_company', { company: row.company }));
  show(row.companyPick, legal);
  if (legal) updateCompanies(row, companies);
}

function updateCompanies(row, companies) {
  const signature = JSON.stringify(companies);
  if (signature === row.companies) return;
  row.companies = signature;
  const chosen = row.companySelect.value;
  row.companySelect.replaceChildren(
    tr('option', 'needs-answer.choose_company', { value: '' }),
    ...companies.map(name => el('option', { value: name }, name)));
  // Preselected only when there is no choice to make.
  if (companies.length === 1) row.companySelect.value = companies[0];
  else row.companySelect.value = companies.includes(chosen) ? chosen : '';
}

function updateRow(row, item) {
  row.item = item;
  const answerable = item.field_type !== 'file' && item.field_type !== 'unsupported';
  updateControl(row, item, answerable);
  show(row.form, answerable);
  show(row.cannot, !answerable);
  show(row.title, !answerable);
  setText(row.title, item.question);
  setText(row.spoken, item.question);
  setText(row.meta, t(item.posting_count === 1 ? 'needs-answer.asked_one' : 'needs-answer.asked_many',
    { count: item.posting_count }));
  updatePostings(row, item);

  const s = item.suggestion;
  if (!s && row.suggestion.contains(document.activeElement)) focusRow(row);
  show(row.suggestion, !!s);
  if (s) {
    setText(row.suggestionText,
      t('needs-answer.suggestion', { question: s.question, value: displayValue(s.value) }));
  }
}

function focusRow(row) {
  const target = row.node.querySelector(
    'form:not(.hidden) input, form:not(.hidden) select, form:not(.hidden) textarea, summary');
  if (target) target.focus();
}

function removeRow(key) {
  const row = rows.get(key);
  const hadFocus = row.node.contains(document.activeElement);
  const sibling = row.node.nextElementSibling || row.node.previousElementSibling;
  row.node.remove();
  rows.delete(key);
  if (!hadFocus) return;
  const next = [...rows.values()].find(r => r.node === sibling);
  if (next) focusRow(next);
  else els.heading.focus();
}

/* ── Actions ───────────────────────────────────────────────────── */

function setError(row, message) {
  setText(row.error, message);
  show(row.error, !!message);
  row.holder.querySelectorAll(CONTROLS).forEach(
    node => node.setAttribute('aria-invalid', message ? 'true' : 'false'));
}

async function send(row, path, body, doneKey) {
  if (row.busy) return;
  row.busy = true;
  setError(row, '');
  try {
    const res = await apiJson(path, { method: 'POST', body: { question_key: row.key, ...body } });
    announce(t(doneKey, { count: res.cleared_postings }));
    await refresh();
  } catch (e) {
    console.warn('[needs-answer] Request failed:', e.code);
    setError(row, e.message);
    announce(e.message);
  } finally {
    row.busy = false;
  }
}

function submit(row) {
  const value = row.control && row.control.read();
  if (value === undefined) {
    setError(row, t('needs-answer.enter_answer'));
    announce(t('needs-answer.enter_answer'));
    focusRow(row);
    return;
  }
  const body = { value };
  if (row.item.category === 'legal') {
    if (!row.companySelect.value) {
      setError(row, t('needs-answer.choose_company'));
      announce(t('needs-answer.choose_company'));
      row.companySelect.focus();
      return;
    }
    body.company = row.companySelect.value;
  } else if (!row.scope.classList.contains('hidden') && row.scopeBox.checked) {
    body.company = row.company;
  }
  send(row, '/api/needs-answer/answer', body, 'needs-answer.saved');
}

function decide(row, accept) {
  send(row, '/api/needs-answer/confirm',
    { answer_id: row.item.suggestion.answer_id, accept },
    accept ? 'needs-answer.accepted' : 'needs-answer.rejected');
}

/* ── Screen ────────────────────────────────────────────────────── */

function render(data) {
  const keys = new Set(data.items.map(i => i.question_key));
  // Add and update first so that focus can move to a row that stays.
  data.items.forEach(item => {
    let row = rows.get(item.question_key);
    if (!row) {
      row = createRow(item.question_key);
      rows.set(item.question_key, row);
      els.list.append(row.node);   // existing rows are never moved: moving drops focus
    }
    updateRow(row, item);
  });
  [...rows.keys()].filter(k => !keys.has(k)).forEach(removeRow);

  setText(els.coverage, t('needs-answer.coverage', data.coverage));
  show(els.empty, data.total === 0);
  setText(els.more, t('needs-answer.showing', { shown: data.items.length, total: data.total }));
  show(els.more, data.total > data.items.length);
}

async function refresh() {
  try {
    render(await apiJson(`/api/needs-answer?limit=${LIMIT}`));
    showFacts();
    show(els.loadError, false);
  } catch (e) {
    console.warn('[needs-answer] Could not load:', e.code || e);
    setText(els.loadError, e.message);
    show(els.loadError, true);
  }
}

/** Points to the few facts on Stored info while some of them are missing. */
async function showFacts() {
  try {
    const [known, answers] = await Promise.all(
      [apiJson('/api/answers/standard'), apiJson('/api/answers')]);
    const have = new Set((Array.isArray(answers) ? answers : []).map(a => a.key));
    const open = (known?.core || []).filter(q => !have.has(q.key)).length;
    els.facts.classList.toggle('hidden', !open);
    setText(els.facts, open ? t('needs-answer.facts_first', { count: open }) : '');
  } catch {
    els.facts.classList.add('hidden');       // only a hint
  }
}

export function init() {
  const root = document.getElementById('needs-answer-root');
  if (!root || els) return;
  els = {
    heading: tr('h3', 'needs-answer.title', { id: 'needs-answer-title', tabindex: '-1' }),
    coverage: el('p', { class: 'needs-answer-meta' }),
    facts: el('p', { class: 'needs-answer-notice hidden' }),
    notice: el('p', { class: 'needs-answer-notice' }),
    loadError: el('p', { class: 'needs-answer-error hidden' }),
    empty: tr('p', 'needs-answer.empty', { class: 'needs-answer-meta hidden' }),
    list: el('ul', { class: 'needs-answer-list', 'aria-labelledby': 'needs-answer-title' }),
    more: el('p', { class: 'needs-answer-meta hidden' }),
  };
  root.replaceChildren(el('section', { class: 'needs-answer', 'aria-labelledby': 'needs-answer-title' },
    els.heading, tr('p', 'needs-answer.intro', { class: 'needs-answer-meta' }), els.coverage,
    els.facts, els.notice, els.loadError, els.empty, els.list, els.more));
  subscribe('needs-answer', ['coverage_updated', 'answers_changed', 'postings_updated'], refresh);
}

export function load() {
  if (!els) return;
  setText(els.notice, '');
  refresh();
}

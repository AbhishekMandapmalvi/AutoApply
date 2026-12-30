/* STORED INFORMATION - #stored-info-root
   View and edit profile fields, standing answers and essays, grouped by
   category. Sensitive values stay out of the DOM until revealed.
   Contract: SAD-TASK-032 sections 6 and 8. */
import { t, getLocale } from './i18n.js';
import { apiJson, subscribe } from './live.js';

const CATEGORIES = ['general', 'eligibility', 'legal', 'demographic'];
const VALUE_TYPES = ['text', 'choice', 'multi_choice', 'boolean', 'number', 'date'];
const MASK = '••••••';

// Canonical keys (answers/models.py). `question` is matching data sent to the
// server, so it stays English whatever the UI language; rows show the
// translated `keys.*` label.
const profile = (name, question) => ({
  key: `profile.${name}`, kind: 'profile', type: 'text', category: 'general', question,
});
const standing = (key, type, category, question) => ({
  key, kind: 'standing', type, category, question,
});
const KEYS = [
  profile('first_name', 'First name'),
  profile('last_name', 'Last name'),
  profile('preferred_name', 'Preferred name'),
  profile('email', 'Email'),
  profile('phone', 'Phone'),
  profile('phone_country_code', 'Phone country code'),
  profile('address_line1', 'Address line 1'),
  profile('address_line2', 'Address line 2'),
  profile('city', 'City'),
  profile('state', 'State or region'),
  profile('zip_code', 'Postal code'),
  profile('country', 'Country'),
  profile('location', 'Location'),
  profile('linkedin_url', 'LinkedIn profile'),
  profile('portfolio_url', 'Portfolio website'),
  profile('github_url', 'GitHub profile'),
  standing('standing.work_authorization', 'boolean', 'eligibility',
    'Are you authorized to work in this country?'),
  standing('standing.requires_sponsorship', 'boolean', 'eligibility',
    'Will you require visa sponsorship?'),
  standing('standing.salary_expectation', 'text', 'general', 'Salary expectation'),
  standing('standing.start_date', 'text', 'general', 'Earliest start date'),
  standing('standing.willing_to_relocate', 'boolean', 'general', 'Are you willing to relocate?'),
  standing('standing.years_experience', 'number', 'general', 'Years of experience'),
  standing('demographic.gender', 'choice', 'demographic', 'Gender'),
  standing('demographic.race_ethnicity', 'choice', 'demographic', 'Race or ethnicity'),
  standing('demographic.hispanic_latino', 'choice', 'demographic', 'Hispanic or Latino'),
  standing('demographic.veteran_status', 'choice', 'demographic', 'Veteran status'),
  standing('demographic.disability_status', 'choice', 'demographic', 'Disability status'),
];
let KEY_DEFS = new Map(KEYS.map(def => [def.key, def]));

const ui = {};               // static elements built by init()
const rows = new Map();      // row id -> <li>
const signatures = new WeakMap(); // <li> -> what it was built from
const revealed = new Set();  // answer ids whose value is shown
let answers = [];
// GET /api/answers/standard: the few facts asked first, and the questions that have one
// answer everywhere, with the answer that follows from the facts.
const NOTHING = { home: null, questions: [], core: [], countries: {}, derived: {}, per_company: [] };
let standard = NOTHING;
const changing = new Set();  // keys whose worked-out answer the owner is replacing
let editing = null;          // state of the open form, or null
const pending = new Map();   // key -> what is entered in its row but not saved
const stores = new Map();    // key -> saves its row

const tr = (key, params) => t(`stored-info.${key}`, params);
const slug = text => text.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '');
const optionLabel = option => tr(`options.${slug(option)}`);
const HOME_KEYS = ['standing.work_authorization', 'standing.requires_sponsorship'];
const countryName = code =>
  new Intl.DisplayNames([getLocale()], { type: 'region' }).of(code);

function keyLabel(key) {
  // The general answers about the right to work count for the owner's own country.
  const country = HOME_KEYS.includes(key) ? standard.home : (key.match(/\.([A-Z]{2})$/) || [])[1];
  if (key.startsWith('core.')) return tr(`core.${key.slice(5)}`);
  const name = key.replace(/^standing\.(?=work_auth|requires_sp)|^shared\.|\.[A-Z]{2}$/g, '');
  if (country) return tr(`standard.${name}`, { country: countryName(country) });
  return tr(key.startsWith('shared.') ? `standard.${name}` : `keys.${key.replace('.', '_')}`);
}

/** Canonical keys and standard questions, which also give canonical keys their options. */
function definitions() {
  const extra = new Map([...standard.core, ...standard.questions].map(q => [q.key, {
    key: q.key, kind: 'standing', type: q.value_type, category: q.category,
    question: q.question, options: q.options,
  }]));
  const defs = KEYS.map(def => {
    const options = extra.get(def.key)?.options;
    extra.delete(def.key);
    return options?.length ? { ...def, options } : def;
  });
  const citizenship = extra.get('core.citizenship');
  if (citizenship) citizenship.options = 'countries';
  return [...defs, ...extra.values()];
}

const coreKeys = () => standard.core.map(q => q.key);

/** What follows from the facts for a key: a value, 'per_company', or null. */
function workedOut(key) {
  if (standard.per_company.includes(key)) return 'per_company';
  return standard.questions.find(q => q.key === key)?.derived ?? standard.derived[key] ?? null;
}

/** Whether an unanswered row would only repeat another one. */
function redundant(def) {
  const answered = key => answers.some(a => a.key === key && !a.company);
  if (!standard.home) return false;
  if (HOME_KEYS.includes(def.key)) return true;        // asked by country instead
  return HOME_KEYS.some(key => answered(key)
    && def.key === `${key.replace('standing.', 'shared.')}.${standard.home}`);
}

/* ── DOM helpers ─────────────────────────────────────────────── */

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === null) continue;
    if (name === 'i18n') {
      node.dataset.i18n = `stored-info.${value}`;
      node.textContent = tr(value);
    } else if (name === 'class') node.className = value;
    else if (name === 'text') node.textContent = value;
    else node.setAttribute(name, value);
  }
  node.append(...children.filter(Boolean));
  return node;
}

function button(labelKey, style, onClick, props = {}) {
  const node = el('button', { type: 'button', class: `btn btn-sm ${style}`, i18n: labelKey, ...props });
  node.addEventListener('click', onClick);
  return node;
}

function announce(message) {
  const status = document.getElementById('screen-stored-info-status');
  if (status) status.textContent = message;
}

function showError(message) {
  ui.error.textContent = message;
}

/* ── Values ──────────────────────────────────────────────────── */

function formatValue(value) {
  if (typeof value === 'boolean') return tr(value ? 'yes' : 'no');
  if (Array.isArray(value)) return value.join(', ');
  return String(value ?? '');
}

/** A group that behaves like one field: `value` is one chosen entry per line. */
function group(id, value, build) {
  const node = el('div', { id, class: 'stored-info-group', role: 'group' });
  const api = build(node);
  Object.defineProperty(node, 'value', {
    get: () => api.get().join('\n'),
    set: text => api.set(String(text).split('\n').filter(Boolean)),
  });
  node.focus = () => node.querySelector('input, select')?.focus();
  node.value = Array.isArray(value) ? value.join('\n') : '';
  return node;
}

/** Tick all that apply. The last option, "none of these", excludes the others. */
const checkGroup = (id, value, options) => group(id, value, node => {
  const none = options[options.length - 1];
  const boxes = options.map(o => el('input', { type: 'checkbox', value: o }));
  boxes.forEach((box, i) => {
    node.append(el('label', { class: 'stored-info-check' }, box,
      el('span', { i18n: `options.${slug(options[i])}` })));
    box.addEventListener('change', () => {
      if (box.checked) boxes.forEach(b => { if ((b.value === none) !== (box.value === none)) b.checked = false; });
    });
  });
  return {
    get: () => boxes.filter(b => b.checked).map(b => b.value),
    set: values => boxes.forEach(b => { b.checked = values.includes(b.value); }),
  };
});

/** One or more countries, by their English name. */
const countryGroup = (id, value) => group(id, value, node => {
  const names = Object.entries(standard.countries)
    .map(([code, name]) => ({ name, label: countryName(code) || name }))
    .sort((a, b) => a.label.localeCompare(b.label, getLocale()));
  const add = chosen => {
    const select = el('select', { class: 'form-input', 'aria-label': tr('core.citizenship') },
      el('option', { value: '', i18n: 'choose' }),
      ...names.map(n => el('option', { value: n.name, text: n.label })));
    select.value = chosen;
    node.insertBefore(select, more);
    return select;
  };
  const more = button('add_country', 'btn-ghost', () => add('').focus());
  node.append(more);
  const selects = () => [...node.querySelectorAll('select')];
  return {
    get: () => [...new Set(selects().map(s => s.value).filter(Boolean))],
    set: values => {
      selects().forEach(s => s.remove());
      (values.length ? values : ['']).forEach(add);
    },
  };
});

/** The control for one value type, filled with `value`. */
function valueControl(type, kind, value, options = [], id = 'stored-info-value') {
  const props = { id, class: 'form-input' };
  if (options === 'countries') return countryGroup(id, value);
  if (options.length && type === 'multi_choice') return checkGroup(id, value, options);
  if (options.length) {
    const own = value && !options.includes(value) ? [value] : [];   // typed before there was a list
    const select = el('select', props,
      el('option', { value: '', i18n: 'choose' }),
      ...own.map(o => el('option', { value: o, text: o })),
      ...options.map(o => el('option', { value: o, i18n: `options.${slug(o)}` })));
    select.value = value || '';
    return select;
  }
  if (type === 'boolean') {
    const select = el('select', props,
      el('option', { value: '', i18n: 'choose' }),
      el('option', { value: 'true', i18n: 'yes' }),
      el('option', { value: 'false', i18n: 'no' }));
    if (typeof value === 'boolean') select.value = String(value);
    return select;
  }
  let node;
  if (type === 'multi_choice' || kind === 'essay') {
    node = el('textarea', { ...props, rows: kind === 'essay' ? 8 : 4, maxlength: 10000 });
    node.value = Array.isArray(value) ? value.join('\n') : String(value ?? '');
  } else {
    const inputType = type === 'number' || type === 'date' ? type : 'text';
    node = el('input', {
      ...props, type: inputType, autocomplete: 'off',
      step: type === 'number' ? 'any' : undefined,
      maxlength: inputType === 'text' ? 10000 : undefined,
    });
    node.value = String(value ?? '');
  }
  return node;
}

function readValue(type, control) {
  const raw = control.value.trim();
  if (type === 'boolean') return raw === 'true';
  if (type === 'number') return Number(raw);
  if (type === 'multi_choice') return raw.split('\n').map(s => s.trim()).filter(Boolean);
  return raw;
}

/* ── Form (add and edit) ─────────────────────────────────────── */

function field(id, labelKey, control, hintKey) {
  const hint = hintKey
    ? el('span', { class: 'form-hint', id: `${id}-hint`, i18n: hintKey }) : null;
  if (hint) control.setAttribute('aria-describedby', hint.id);
  return el('div', { class: 'form-group' },
    el('label', { for: id, i18n: labelKey }), control, hint);
}

function selectControl(id, prefix, values, current) {
  const select = el('select', { id, class: 'form-input' },
    ...values.map(v => el('option', { value: v, i18n: `${prefix}.${v}` })));
  select.value = current;
  return select;
}

/** Open the form for `answer` (edit), a canonical `def` (add) or neither. */
function openForm({ answer = null, def = null, opener }) {
  const keyDef = def || (answer && KEY_DEFS.get(answer.key)) || null;
  editing = {
    answer,
    def: keyDef,
    opener,
    kind: answer ? answer.kind : keyDef ? keyDef.kind : 'standing',
    type: keyDef ? keyDef.type : answer ? answer.value_type : 'text',
    // A sensitive value is not put in the form until the owner asks for it.
    hidden: !!answer && answer.sensitive && !revealed.has(answer.id),
  };
  renderForm();
}

function closeForm() {
  if (!editing) return;
  const { opener } = editing;
  editing = null;
  ui.formHost.replaceChildren();
  if (opener && opener.isConnected) opener.focus();
  else ui.addButton.focus();
}

function renderValueSlot(value) {
  if (editing.hidden) {
    const show = button('reveal_to_edit', 'btn-ghost', () => {
      editing.hidden = false;
      renderValueSlot(editing.answer.value);
      editing.control.focus();
    }, { id: 'stored-info-reveal-value' });
    editing.control = null;
    editing.slot.replaceChildren(el('div', { class: 'form-group' },
      el('span', { class: 'stored-info-mask', 'aria-hidden': 'true', text: MASK }), show));
    return;
  }
  const options = editing.def?.options || [];
  editing.control = valueControl(editing.type, editing.kind, value, options);
  const hint = editing.type === 'multi_choice' && !options.length ? 'one_per_line'
    : editing.type === 'choice' && !options.length ? 'choice_hint' : null;
  editing.slot.replaceChildren(field('stored-info-value', 'value', editing.control, hint));
}

function renderForm() {
  const { answer, def } = editing;
  const controls = {};
  editing.slot = el('div');

  const title = def ? keyLabel(def.key) : tr(answer ? 'edit_title' : 'add_title');
  const form = el('form',
    { class: 'card stored-info-form', 'aria-labelledby': 'stored-info-form-title', novalidate: '' },
    el('h3', { id: 'stored-info-form-title', text: title }));

  if (!def && !answer) {
    controls.kind = selectControl('stored-info-kind', 'kinds', ['standing', 'essay'], editing.kind);
    form.append(field('stored-info-kind', 'kind', controls.kind));
  }
  if (!def) {
    controls.question = el('input', {
      id: 'stored-info-question', class: 'form-input', type: 'text',
      maxlength: 10000, autocomplete: 'off',
    });
    controls.question.value = answer ? answer.question : '';
    controls.category = selectControl('stored-info-category', 'categories', CATEGORIES,
      answer ? answer.category : 'general');
    controls.type = selectControl('stored-info-type', 'types', VALUE_TYPES, editing.type);
    const typeField = field('stored-info-type', 'value_type', controls.type);
    typeField.classList.toggle('hidden', editing.kind === 'essay');
    form.append(
      field('stored-info-question', 'question', controls.question),
      field('stored-info-category', 'category', controls.category),
      typeField);
    // A new type or kind needs a new control.
    const retype = () => {
      editing.kind = controls.kind ? controls.kind.value : editing.kind;
      if (editing.kind === 'essay') controls.type.value = 'text';
      editing.type = controls.type.value;
      typeField.classList.toggle('hidden', editing.kind === 'essay');
      editing.hidden = false;
      renderValueSlot('');
    };
    controls.type.addEventListener('change', retype);
    if (controls.kind) controls.kind.addEventListener('change', retype);
  }

  controls.company = el('input', {
    id: 'stored-info-company', class: 'form-input', type: 'text',
    maxlength: 200, autocomplete: 'off',
  });
  controls.company.value = (answer && answer.company) || '';
  controls.error = el('p', { class: 'stored-info-error', role: 'alert' });
  controls.save = el('button', { type: 'submit', class: 'btn btn-sm btn-primary', i18n: 'save' });

  form.append(
    editing.slot,
    field('stored-info-company', 'company', controls.company, 'company_hint'),
    controls.error,
    el('div', { class: 'stored-info-actions' },
      controls.save, button('cancel', 'btn-ghost', closeForm)));
  form.addEventListener('submit', e => { e.preventDefault(); save(controls); });
  form.addEventListener('keydown', e => { if (e.key === 'Escape') closeForm(); });

  renderValueSlot(answer ? answer.value : '');
  ui.formHost.replaceChildren(form);
  (controls.kind || controls.question || editing.control || controls.company).focus();
  form.scrollIntoView({ block: 'nearest' });
}

async function save(controls) {
  const current = editing;
  const { answer, def } = current;
  const company = controls.company.value.trim();
  const question = controls.question ? controls.question.value.trim() : null;
  const fail = message => { controls.error.textContent = message; };
  const body = {};

  if (question === '') return fail(tr('question_required'));
  if (current.control) {
    if (!current.control.value.trim()) return fail(tr('value_required'));
    body.value = readValue(current.type, current.control);
  }
  // PATCH treats a missing company as "unchanged", so it cannot be cleared.
  if (answer && answer.company && !company) return fail(tr('company_cannot_clear'));

  if (answer) {
    if (question !== null) body.question = question;
    if (!def) {
      body.category = controls.category.value;
      if ('value' in body) body.value_type = current.type;
    }
    if (company && company !== answer.company) body.company = company;
  } else {
    Object.assign(body, def
      ? { kind: def.kind, key: def.key, question: def.question, value_type: def.type, category: def.category }
      : { kind: current.kind, question, value_type: current.type, category: controls.category.value });
    if (company) body.company = company;
  }

  // A flag, not `disabled`: disabling the button would drop keyboard focus.
  if (current.busy) return;
  current.busy = true;
  try {
    const saved = await apiJson(answer ? `/api/answers/${answer.id}` : '/api/answers',
      { method: answer ? 'PATCH' : 'POST', body });
    if (editing === current) closeForm();
    announce(tr('saved'));
    await refresh();
    // A new row replaces the control that opened the form.
    const row = !answer && saved && rows.get(`a${saved.id}`);
    if (row) row.querySelector('button').focus();
  } catch (e) {
    fail(e.message);
  } finally {
    current.busy = false;
  }
}

/* ── List ────────────────────────────────────────────────────── */

function shownValue(key, value) {
  const options = KEY_DEFS.get(key)?.options;
  const known = Array.isArray(options) ? options : [];
  const one = v => (known.includes(v) ? optionLabel(v) : formatValue(v));
  if (!Array.isArray(value)) return one(value);
  return value.map(one).join(known.length ? '\n' : ', ');
}

/** An answer that follows from the facts: shown, and replaced by the owner's own on request. */
function derivedRow(def) {
  const name = keyLabel(def.key);
  const value = workedOut(def.key);
  const id = `d${def.key}`;
  const masked = def.category === 'eligibility' && !revealed.has(id);
  const actions = el('div', { class: 'stored-info-actions' });
  if (def.category === 'eligibility') {
    actions.append(button(masked ? 'reveal' : 'hide', 'btn-ghost', () => {
      if (!revealed.delete(id)) revealed.add(id);
      render();
    }, { 'data-action': 'reveal', 'aria-pressed': String(!masked),
      'aria-label': tr(masked ? 'reveal_named' : 'hide_named', { name }) }));
  }
  actions.append(button('change', 'btn-ghost', () => {
    changing.add(def.key);
    render();
    document.getElementById(`stored-info-c-${slug(def.key)}`)?.focus();
  }, { 'data-action': 'change', 'aria-label': tr('change_named', { name }) }));
  const shown = value === 'per_company' ? tr('per_company') : shownValue(def.key, value);
  return [
    el('div', { class: 'stored-info-text' },
      el('span', { class: 'stored-info-name', text: name }),
      masked
        ? el('span', { class: 'stored-info-value' },
          el('span', { class: 'stored-info-mask', 'aria-hidden': 'true', text: MASK }),
          el('span', { class: 'sr-only', i18n: 'hidden_value' }))
        : el('span', { class: 'stored-info-value', text: shown }),
      el('span', { class: 'stored-info-meta', i18n: 'worked_out' })),
    actions,
  ];
}

function answerRow(answer) {
  const name = KEY_DEFS.has(answer.key) ? keyLabel(answer.key) : answer.question;
  const masked = answer.sensitive && !revealed.has(answer.id);
  const value = el('span', { class: 'stored-info-value', id: `stored-info-v${answer.id}` });
  if (masked) {
    value.append(
      el('span', { class: 'stored-info-mask', 'aria-hidden': 'true', text: MASK }),
      el('span', { class: 'sr-only', i18n: 'hidden_value' }));
  } else {
    value.textContent = shownValue(answer.key, answer.value);
  }

  const meta = [tr(`kinds.${answer.kind}`)];
  if (answer.company) meta.push(tr('only_for', { company: answer.company }));

  const actions = el('div', { class: 'stored-info-actions' });
  if (answer.sensitive) {
    actions.append(button(masked ? 'reveal' : 'hide', 'btn-ghost', () => {
      if (!revealed.delete(answer.id)) revealed.add(answer.id);
      render();
    }, {
      'data-action': 'reveal',
      'aria-pressed': String(!masked),
      'aria-controls': value.id,
      'aria-label': tr(masked ? 'reveal_named' : 'hide_named', { name }),
    }));
  }
  actions.append(
    button('edit', 'btn-ghost', e => openForm({ answer, opener: e.currentTarget }),
      { 'data-action': 'edit', 'aria-label': tr('edit_named', { name }) }),
    button('delete', 'btn-ghost', () => remove(answer, name),
      { 'data-action': 'delete', 'aria-label': tr('delete_named', { name }) }));

  return [
    el('div', { class: 'stored-info-text' },
      el('span', { class: 'stored-info-name', text: name }),
      value,
      el('span', { class: 'stored-info-meta', text: meta.join(' · ') })),
    actions,
  ];
}

/** Answer and save in the row itself. */
function chooseRow(def) {
  const id = `stored-info-c-${slug(def.key)}`;
  const control = valueControl(def.type, def.kind, '', def.options, id);
  control.dataset.action = 'choose';
  const kept = pending.get(def.key);
  if (kept !== undefined) control.value = kept;
  const remember = () => {
    if (control.value.trim()) pending.set(def.key, control.value);
    else pending.delete(def.key);
    updateSaveAll();
  };
  control.addEventListener('input', remember);
  control.addEventListener('change', remember);
  const error = el('span', { class: 'stored-info-error', role: 'alert' });
  let busy = false;
  /** The stored answer, or null after showing the error in the row. */
  const store = async () => {
    if (busy) return null;
    if (!control.value.trim()) { error.textContent = tr('value_required'); control.focus(); return null; }
    busy = true;
    error.textContent = '';
    try {
      const saved = await apiJson('/api/answers', { method: 'POST', body: {
        kind: def.kind, key: def.key, question: def.question, value_type: def.type,
        category: def.category, value: readValue(def.type, control) } });
      pending.delete(def.key);
      changing.delete(def.key);
      return saved;
    } catch (e) {
      error.textContent = e.message;
      return null;
    } finally {
      busy = false;
      updateSaveAll();
    }
  };
  stores.set(def.key, store);
  const storeOne = async () => {
    const saved = await store();
    if (!saved) return;
    announce(tr('saved'));
    await refresh();
    rows.get(`a${saved.id}`)?.querySelector('button').focus();
  };
  const name = keyLabel(def.key);
  const grouped = control.getAttribute('role') === 'group';
  if (grouped) control.setAttribute('aria-label', name);
  const hint = def.key === 'core.companies'
    ? el('span', { class: 'form-hint', id: `${id}-hint`, i18n: 'core.companies_hint' }) : null;
  if (hint) control.setAttribute('aria-describedby', hint.id);
  return [
    el('div', { class: 'stored-info-text' },
      el(grouped ? 'span' : 'label', { class: 'stored-info-name', for: grouped ? null : id, text: name }),
      hint, error),
    el('div', { class: 'stored-info-actions stored-info-choose' }, control,
      button('save', 'btn-ghost', storeOne,
        { 'data-action': 'save', 'aria-label': tr('save_named', { name }) })),
  ];
}

function updateSaveAll() {
  ui.saveAll.classList.toggle('hidden', !pending.size);
  ui.saveAllText.textContent = pending.size ? tr('unsaved', { count: pending.size }) : '';
}

/** One request at a time; a row that fails keeps its value and shows why. */
async function saveAll() {
  if (ui.savingAll) return;
  ui.savingAll = true;
  let count = 0;
  try {
    for (const key of [...pending.keys()]) {
      if (await stores.get(key)?.()) count += 1;
    }
  } finally {
    ui.savingAll = false;
  }
  await refresh();
  announce(tr('saved_count', { count }));
  ui.addButton.focus();
}

function unsetRow(def) {
  if (workedOut(def.key) !== null && !changing.has(def.key)) return derivedRow(def);
  if (def.kind === 'standing') return chooseRow(def);
  const name = keyLabel(def.key);
  return [
    el('div', { class: 'stored-info-text' },
      el('span', { class: 'stored-info-name', text: name }),
      el('span', { class: 'stored-info-unset', i18n: 'not_set' })),
    el('div', { class: 'stored-info-actions' },
      button('add', 'btn-ghost', e => openForm({ def, opener: e.currentTarget }),
        { 'data-action': 'add', 'aria-label': tr('add_named', { name }) })),
  ];
}

/** The rows of one list: canonical keys in order, then everything else. The first list has the
    facts; what no fact answers and only some forms ask is in the folded list of its category. */
function entries(list) {
  const [category, folded] = list.split(':');
  const core = coreKeys();
  const inList = def => (category === 'core' ? core.includes(def.key)
    : def.category === category && !core.includes(def.key));
  const optional = def => def.kind === 'standing' && category !== 'core'
    && standard.core.length > 0 && workedOut(def.key) === null;
  const out = [];
  const used = new Set();
  const addAnswer = a => {
    used.add(a.id);
    out.push({ id: `a${a.id}`, data: a, build: () => answerRow(a) });
  };
  for (const def of [...KEY_DEFS.values()].filter(inList)
    .sort((a, b) => (category === 'core' ? core.indexOf(a.key) - core.indexOf(b.key) : 0))) {
    const stored = answers.filter(a => a.key === def.key);
    if (!folded) stored.forEach(addAnswer);
    if (!stored.some(a => !a.company) && !redundant(def) && optional(def) === !!folded) {
      const data = [def, workedOut(def.key), changing.has(def.key)];
      out.push({ id: `k${def.key}`, data, build: () => unsetRow(def) });
    }
  }
  if (folded || category === 'core') return out;
  // A keyed answer is listed with its key above, whatever its category says.
  answers
    .filter(a => a.category === category && !used.has(a.id) && !KEY_DEFS.has(a.key))
    .sort((a, b) => a.id - b.id)
    .forEach(addAnswer);
  return out;
}

// Rows are updated in place so keyboard focus survives a refresh.
function render() {
  const focused = document.activeElement;
  const focusRow = focused && focused.closest ? focused.closest('.stored-info-row') : null;
  const focusAction = focusRow && focused.dataset.action;
  const focusId = focusRow && focusRow.dataset.row;

  const seen = new Set();
  for (const [name, list] of Object.entries(ui.lists)) {
    const found = entries(name);
    if (name.endsWith(':folded')) {
      ui.folds[name].classList.toggle('hidden', !found.length);
      ui.folds[name].querySelector('summary').textContent = tr('optional', { count: found.length });
    }
    if (name === 'core') ui.coreSection.classList.toggle('hidden', !found.length);
    found.forEach((entry, index) => {
      let row = rows.get(entry.id);
      if (!row) {
        row = el('li', { class: 'stored-info-row', 'data-row': entry.id });
        rows.set(entry.id, row);
      }
      const signature = JSON.stringify(
        [getLocale(), standard.home, entry.data, revealed.has(entry.data.id ?? `d${entry.id.slice(1)}`)]);
      if (signatures.get(row) !== signature) {
        row.replaceChildren(...entry.build());
        // Kept off the element: the signature holds the value.
        signatures.set(row, signature);
      }
      if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
      seen.add(entry.id);
    });
  }
  for (const [id, row] of rows) {
    if (!seen.has(id)) {
      if (id.startsWith('k')) {            // answered elsewhere
        pending.delete(id.slice(1));
        stores.delete(id.slice(1));
      }
      row.remove();
      rows.delete(id);
    }
  }

  updateSaveAll();

  if (focusAction && !focused.isConnected) {
    const row = rows.get(focusId);
    const target = row && row.querySelector(`[data-action="${focusAction}"]`);
    (target || ui.addButton).focus();
  }
}

async function refresh() {
  try {
    const [list, known] = await Promise.all(
      [apiJson('/api/answers'), apiJson('/api/answers/standard').catch(() => null)]);
    answers = Array.isArray(list) ? list : [];
    // Without the standard questions the stored answers must still show.
    if (known) standard = { ...NOTHING, ...known };
    KEY_DEFS = new Map(definitions().map(def => [def.key, def]));
  } catch (e) {
    ui.loadFailed = true;
    showError(e.message);
    return;
  }
  if (ui.loadFailed) {
    ui.loadFailed = false;
    showError('');
  }
  render();
}

/* ── Actions ─────────────────────────────────────────────────── */

async function act(request, done) {
  showError('');
  try {
    const result = await request();
    announce(done(result));
  } catch (e) {
    showError(e.message);
  }
  await refresh();
}

function remove(answer, name) {
  if (!window.confirm(tr('confirm_delete', { name }))) return;
  act(() => apiJson(`/api/answers/${answer.id}`, { method: 'DELETE' }), () => tr('deleted'));
}

function deleteAll() {
  if (!window.confirm(tr('confirm_delete_all'))) return;
  closeForm();
  ui.report.replaceChildren();
  act(() => apiJson('/api/answers', { method: 'DELETE', body: { confirm: 'DELETE' } }),
    () => tr('all_deleted'));
}

function exportAll() {
  act(async () => {
    const data = await apiJson('/api/answers/export');
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
    const link = el('a', { href: url, download: 'stored-info.json' });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }, () => tr('exported'));
}

function importExisting() {
  ui.report.replaceChildren();
  act(() => apiJson('/api/answers/import', { method: 'POST' }), result => {
    const imported = (result && result.imported) || [];
    const skipped = (result && result.skipped) || [];
    const summary = tr('import_done', { imported: imported.length, skipped: skipped.length });
    ui.report.replaceChildren(
      el('p', { text: summary }),
      el('ul', {}, ...skipped.map(item => el('li', {
        text: `${item.question}: ${t(`common.reason.${item.reason}`)}`,
      }))));
    return summary;
  });
}

/* ── Screen module ───────────────────────────────────────────── */

export function init() {
  const root = document.getElementById('stored-info-root');
  if (!root || ui.lists) return;

  ui.addButton = button('add_answer', 'btn-primary',
    e => openForm({ opener: e.currentTarget }), { id: 'stored-info-add' });
  ui.error = el('p', { class: 'stored-info-error', role: 'alert' });
  ui.formHost = el('div');
  ui.saveAllText = el('span', { role: 'status' });
  ui.saveAll = el('div', { class: 'stored-info-save-all hidden' }, ui.saveAllText,
    button('save_all', 'btn-primary', saveAll, { id: 'stored-info-save-all' }));
  ui.report = el('div', { class: 'stored-info-report' });
  ui.lists = { core: el('ul', { class: 'stored-info-list' }) };
  ui.folds = {};
  ui.coreSection = el('section', {
    class: 'card stored-info-section hidden', 'data-category': 'core',
    'aria-labelledby': 'stored-info-h-core',
  }, el('h3', { id: 'stored-info-h-core', i18n: 'core.title' }),
  el('p', { class: 'form-hint', i18n: 'core.intro' }), ui.lists.core);

  const sections = CATEGORIES.map(category => {
    const headingId = `stored-info-h-${category}`;
    ui.lists[category] = el('ul', { class: 'stored-info-list' });
    const folded = `${category}:folded`;
    ui.lists[folded] = el('ul', { class: 'stored-info-list' });
    ui.folds[folded] = el('details', { class: 'stored-info-optional hidden' },
      el('summary'), ui.lists[folded]);
    return el('section', {
      class: 'card stored-info-section', 'data-category': category, 'aria-labelledby': headingId,
    }, el('h3', { id: headingId, i18n: `categories.${category}` }), ui.lists[category],
    ui.folds[folded]);
  });

  root.append(
    el('p', { class: 'screen-intro', i18n: 'intro' }),
    el('div', { class: 'stored-info-toolbar' },
      ui.addButton,
      el('details', { class: 'stored-info-more' }, el('summary', { i18n: 'more' }),
        el('div', { class: 'stored-info-actions' },
          button('import', 'btn-ghost', importExisting, { id: 'stored-info-import' }),
          button('export', 'btn-ghost', exportAll, { id: 'stored-info-export' }),
          button('delete_all', 'btn-danger', deleteAll, { id: 'stored-info-delete-all' })))),
    ui.error, ui.report, ui.formHost, ui.coreSection, ...sections, ui.saveAll);

  subscribe('stored-info', ['answers_changed'], refresh);
}

export function load() {
  if (!ui.lists) return;
  // Showing the screen again masks everything again.
  revealed.clear();
  changing.clear();
  if (editing && editing.answer && editing.answer.sensitive) closeForm();
  ui.report.replaceChildren();
  showError('');
  render();
  return refresh();
}

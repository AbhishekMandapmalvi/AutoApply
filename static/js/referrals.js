/* REFERRALS (#256): ask someone at the company before applying.
   Used by ready-queue.js, at the top of the Apply page. The app only offers search links and a
   message to copy: the owner searches, sends and reports. Nothing here opens LinkedIn itself. */
import { t, getLocale } from './i18n.js';
import { apiJson } from './live.js';

const RELATIONS = ['colleague', 'classmate', 'friend', 'other'];

let box = null;
let host = null;                 // {announce, showError, reload}
let busy = false;
let sequence = 0;                // drops answers that arrive after a newer one
const open = new Set();          // ids of the unfolded cards
const drafts = new Map();        // "card:person:kind" -> message the owner changed
const replying = new Set();      // "card:person" whose reply form is open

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

function button(key, onClick, { primary = false, describedBy = null } = {}) {
  const node = translated('button', `btn btn-sm ${primary ? 'btn-primary' : 'btn-ghost'}`, key);
  node.type = 'button';
  node.dataset.referral = key.split('.').pop();
  if (describedBy) node.setAttribute('aria-describedby', describedBy);
  node.addEventListener('click', onClick);
  return node;
}

function outside(url, text, className = 'btn btn-sm btn-ghost') {
  if (!/^https?:\/\//i.test(url || '')) return null;
  const link = el('a', className, text);
  link.href = url;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

function field(id, key, input) {
  const wrap = el('div', 'referral-field');
  const label = translated('label', '', key);
  label.htmlFor = input.id = id;
  input.classList.add('form-control');
  wrap.append(label, input);
  return wrap;
}

export function init(callbacks) {
  host = callbacks;
  box = el('section', 'referrals hidden');
  box.setAttribute('aria-labelledby', 'referrals-title');
  const title = translated('h3', 'ready-queue-heading', 'referrals.title');
  title.id = 'referrals-title';
  box.append(title, translated('p', 'referrals-intro', 'referrals.intro'),
    el('div', 'referrals-cards'), textsForm());
  return box;
}

export async function load() {
  const mine = ++sequence;
  let data;
  try {
    data = await apiJson('/api/referrals');
  } catch (e) {
    console.warn('[referrals] Could not load:', e);     // the queue below still works
    return;
  }
  if (mine === sequence) render(data);
}

/** Unfold the card of this queue item. */
export async function show(queueId) {
  await load();
  const card = box.querySelector(`[data-queue="${queueId}"]`);
  if (!card) return;
  card.open = true;
  card.scrollIntoView({ block: 'start' });
  card.querySelector('summary').focus();
}

function render(data) {
  const items = data.items || [];
  const cards = box.querySelector('.referrals-cards');
  const old = new Map([...cards.children].map(card => [Number(card.dataset.id), card]));
  const active = document.activeElement;
  const last = active && cards.contains(active)
    ? [Number(active.closest('.referral').dataset.id), active.id, active.dataset.referral] : null;
  items.forEach((item, index) => {
    const signature = JSON.stringify([getLocale(), item, [...replying]]);
    let card = old.get(item.id);
    old.delete(item.id);
    if (!card || card.dataset.signature !== signature) {
      const next = newCard(item);
      next.dataset.signature = signature;
      if (card) card.replaceWith(next);
      card = next;
    }
    if (cards.children[index] !== card) cards.insertBefore(card, cards.children[index] || null);
  });
  old.forEach(card => card.remove());
  if (last && !active.isConnected) {
    const card = cards.querySelector(`[data-id="${last[0]}"]`);
    const same = card && ((last[1] && card.querySelector(`#${CSS.escape(last[1])}`))
      || (last[2] && card.querySelector(`[data-referral="${last[2]}"]`)));
    (same || (card && card.querySelector('summary')) || document.getElementById('screen-queue-title')
      )?.focus();
  }
  box.classList.toggle('hidden', !items.length);
  const form = box.querySelector('.referral-texts');
  if (data.texts && !form.contains(document.activeElement) && !form.dataset.changed) {
    for (const [name, value] of Object.entries(data.texts)) {
      form.querySelector(`#referral-text-${name}`).value = value;
    }
  }
}

/** Send, then show what the server answers. True if it worked. */
async function send(url, body, announced, method = 'POST') {
  if (busy) return false;
  busy = true;
  host.showError('');
  try {
    const data = await apiJson(url, { method, body });
    sequence++;
    if (data.items) render(data);
    if (announced) host.announce(t(announced));
    return true;
  } catch (e) {
    host.showError(e.message);
    return false;
  } finally {
    busy = false;
    host.reload();
  }
}

const day = value => new Date(value).toLocaleDateString(getLocale(), { dateStyle: 'medium' });

function newCard(item) {
  const card = el('details', `referral card referral-${item.stage}`);
  card.dataset.id = item.id;
  card.dataset.queue = item.queue_id;
  card.open = open.has(item.id);
  card.addEventListener('toggle', () => (card.open ? open.add(item.id) : open.delete(item.id)));

  const summary = el('summary');
  summary.id = `referral-title-${item.id}`;
  summary.append(el('span', 'referral-company', item.company), el('span', 'referral-job', item.title),
    translated('span', 'referral-stage', `referrals.stage.${item.stage}`));
  card.append(summary);

  if (item.stage === 'gone') {
    card.append(el('p', '', [t('referrals.gone'), item.reason].filter(Boolean).join(' ')),
      actions(button('referrals.ok', () => end(item, 'seen'), { primary: true })));
    return card;
  }
  const asked = item.people.filter(person => person.asked);
  const others = item.people.filter(person => !person.asked);
  if (item.stage !== 'find') card.append(...answers(item, asked));
  if (item.can_ask) {
    if (asked.length) card.append(translated('h4', '', 'referrals.second'));
    card.append(searches(item));
    if (others.length) {
      const list = el('ul', 'referral-people');
      list.append(...others.map(person => toAsk(item, person)));
      card.append(translated('h4', '', 'referrals.known'), list);
    }
    card.append(addForm(item));
  }
  const describedBy = summary.id;
  card.append(item.stage === 'find'
    ? actions(button('referrals.nobody', () => end(item, 'nobody'), { describedBy }),
      button('referrals.skip', () => end(item, 'skipped'), { describedBy }))
    : actions(button('referrals.without', () => end(item, 'without'),
      { describedBy, primary: item.stage === 'decide' }),
    ...(item.stage === 'decide' ? [button('referrals.wait',
      () => send(`/api/referrals/${item.id}/wait`), { describedBy })] : [])));
  return card;
}

function actions(...nodes) {
  const row = el('div', 'referral-actions');
  row.append(...nodes.filter(Boolean));
  return row;
}

function end(item, reason) {
  return send(`/api/referrals/${item.id}/end`, { reason }, `referrals.ended.${reason}`);
}

function searches(item) {
  const wrap = el('div', 'referral-search');
  wrap.append(translated('p', '', 'referrals.search'));
  wrap.append(actions(...item.searches.map((search, index) => outside(search.url,
    t(`referrals.search_${search.kind}`, { name: search.name, company: item.company }),
    `btn btn-sm ${index ? 'btn-ghost' : 'btn-primary'}`))));
  wrap.append(translated('p', 'referrals-note', 'referrals.search_note'));
  return wrap;
}

function personLine(item, person) {
  const line = el('p', 'referral-person');
  line.id = `referral-person-${item.id}-${person.id}`;
  line.append(el('strong', '', person.name),
    translated('span', 'referrals-note', `referrals.relation.${person.relation}`));
  return line;
}

function message(item, person, kind, describedBy) {
  const key = `${item.id}:${person.id}:${kind}`;
  const area = el('textarea');
  area.rows = 6;
  area.value = drafts.has(key) ? drafts.get(key) : person[kind];
  area.addEventListener('input', () => drafts.set(key, area.value));
  const copy = button('referrals.copy', async () => {
    try {
      await navigator.clipboard.writeText(area.value);
      host.announce(t('referrals.copied'));
      copy.textContent = t('referrals.copied');
      setTimeout(() => { copy.textContent = t('referrals.copy'); }, 2000);
    } catch (e) {
      console.warn('[referrals] Clipboard refused:', e.name);
      area.select();
      host.showError(t('ready-queue.sheet.copy_failed'));
    }
  }, { describedBy });
  return [field(`referral-${kind}-${item.id}-${person.id}`, `referrals.${kind}`, area), copy];
}

function toAsk(item, person) {
  const row = el('li', 'referral-row');
  const line = personLine(item, person);
  const [area, copy] = message(item, person, 'message', line.id);
  row.append(line, area, actions(copy,
    outside(person.profile_url, t('referrals.profile')),
    button('referrals.sent', () => send(`/api/referrals/${item.id}/asked`, { person_id: person.id },
      'referrals.sent_done'), { primary: true, describedBy: line.id }),
    button('referrals.forget', () => {
      if (!window.confirm(t('referrals.forget_confirm', { name: person.name }))) return;
      drafts.delete(`${item.id}:${person.id}:message`);
      send(`/api/referrals/people/${person.id}`, undefined, 'referrals.forgotten', 'DELETE');
    }, { describedBy: line.id })));
  return row;
}

function answers(item, asked) {
  const list = el('ul', 'referral-people');
  for (const person of asked) {
    const row = el('li', 'referral-row');
    const line = personLine(item, person);
    line.append(el('span', 'referrals-note', t(person.declined ? 'referrals.said_no'
      : 'referrals.asked_on', { when: day(person.asked_at) })));
    row.append(line);
    if (!person.declined) {
      if (item.stage === 'remind') {
        const [area, copy] = message(item, person, 'follow_up', line.id);
        row.append(area, actions(copy, outside(person.profile_url, t('referrals.profile')),
          button('referrals.reminded', () => send(`/api/referrals/${item.id}/reminded`, undefined,
            'referrals.reminded_done'), { primary: true, describedBy: line.id })));
      }
      row.append(reply(item, person, line.id));
    }
    list.append(row);
  }
  const nodes = [list];
  if (item.stage === 'decide') nodes.unshift(translated('p', 'referral-due', 'referrals.decide'));
  if (item.stage === 'remind') nodes.unshift(translated('p', 'referral-due', 'referrals.remind'));
  return nodes;
}

function reply(item, person, describedBy) {
  const key = `${item.id}:${person.id}`;
  const post = (body, announced) => send(`/api/referrals/${item.id}/reply`,
    { person_id: person.id, ...body }, announced);
  const wrap = el('div', 'referral-reply');
  wrap.append(translated('p', '', 'referrals.answered'), actions(
    button('referrals.yes', () => {
      if (replying.has(key)) replying.delete(key); else replying.add(key);
      form.classList.toggle('hidden', !replying.has(key));
      if (replying.has(key)) link.focus();
    }, { primary: true, describedBy }),
    button('referrals.no', () => post({ kind: 'no' }, 'referrals.no_done'), { describedBy }),
    button('referrals.submitted', () => {
      if (window.confirm(t('referrals.submitted_confirm', { name: person.name, company: item.company }))) {
        post({ kind: 'submitted' }, 'referrals.submitted_done');
      }
    }, { describedBy })));

  const form = el('form', `referral-form${replying.has(key) ? '' : ' hidden'}`);
  form.noValidate = true;
  const link = el('input');
  link.type = 'url';
  link.maxLength = 500;
  const agreed = el('input');
  agreed.type = 'checkbox';
  const label = el('label', 'referral-agreed');
  label.append(agreed, el('span', '', t('referrals.agreed', { name: person.name })));
  const save = button('referrals.save', () => {}, { primary: true, describedBy });
  save.type = 'submit';
  form.append(field(`referral-link-${item.id}-${person.id}`, 'referrals.link', link), label,
    translated('p', 'referrals-note', 'referrals.agreed_note'), save);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!link.value.trim() && !agreed.checked) {
      host.showError(t('referrals.need_reply'));
      return;
    }
    if (await post({ kind: 'referred', link: link.value.trim() || null, name_agreed: agreed.checked },
      'referrals.referred_done')) replying.delete(key);
  });
  wrap.append(form);
  return wrap;
}

function addForm(item) {
  const form = el('form', 'referral-form');
  form.noValidate = true;
  const name = el('input');
  name.maxLength = 100;
  name.autocomplete = 'off';
  const url = el('input');
  url.type = 'url';
  url.maxLength = 500;
  const relation = el('select');
  for (const value of RELATIONS) {
    const option = translated('option', '', `referrals.relation.${value}`);
    option.value = value;
    relation.append(option);
  }
  const add = button('referrals.add', () => {});
  add.type = 'submit';
  form.append(translated('h4', '', 'referrals.add_title'),
    field(`referral-name-${item.id}`, 'referrals.name', name),
    field(`referral-url-${item.id}`, 'referrals.profile_url', url),
    field(`referral-relation-${item.id}`, 'referrals.how', relation), add);
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (!name.value.trim()) {
      host.showError(t('referrals.need_name'));
      name.focus();
      return;
    }
    send(`/api/referrals/${item.id}/people`,
      { name: name.value, profile_url: url.value, relation: relation.value }, 'referrals.added');
  });
  return form;
}

function textsForm() {
  const wrap = el('details', 'referral-texts');
  wrap.append(translated('summary', '', 'referrals.texts'),
    translated('p', 'referrals-note', 'referrals.texts_note'));
  const areas = {};
  for (const name of ['message', 'follow_up']) {
    areas[name] = el('textarea');
    areas[name].rows = 6;
    areas[name].maxLength = 2000;
    areas[name].addEventListener('input', () => { wrap.dataset.changed = 'true'; });
    wrap.append(field(`referral-text-${name}`, `referrals.${name}`, areas[name]));
  }
  wrap.append(actions(button('referrals.save_texts', async () => {
    const body = Object.fromEntries(Object.entries(areas).map(([name, area]) => [name, area.value]));
    if (await send('/api/referrals/texts', body, 'referrals.texts_saved', 'PUT')) {
      delete wrap.dataset.changed;
      drafts.clear();
    }
  }, { primary: true })));
  return wrap;
}

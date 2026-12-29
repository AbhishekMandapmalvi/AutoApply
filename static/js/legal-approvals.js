/* ═══════════════════════════════════════════════════════════════
   LEGAL APPROVALS — #legal-approvals-root (TASK-032, FR-032-060)
   One pending text is shown at a time, in full, with the only Approve
   button next to it. There is deliberately no "approve all".
   ═══════════════════════════════════════════════════════════════ */
import { t, getLocale } from './i18n.js';
import { apiJson, subscribe } from './live.js';

let root = null;
let records = [];
let currentId = null;     // text under review; kept across refreshes
let reopened = null;      // withdrawn text the owner asked to review again
let busy = false;
let signature = '';

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  node.append(...children);
  return node;
}

function button(label, className, onClick) {
  return el('button', { type: 'button', className, textContent: label, onclick: onClick });
}

function announce(message) {
  const status = document.getElementById('screen-needs-answer-status');
  if (status) status.textContent = message;
}

function date(iso) {
  return iso ? new Date(iso).toLocaleDateString(getLocale()) : '';
}

function fullText(record) {
  const node = el('p', { className: 'legal-text', textContent: record.text });
  node.style.whiteSpace = 'pre-wrap';
  node.style.overflowWrap = 'anywhere';
  node.style.margin = '12px 0';
  return node;
}

function reviewCard(pending) {
  const index = pending.findIndex(r => r.id === currentId);
  const record = pending[index];
  const heading = el('h4', {
    id: 'legal-review-heading', tabIndex: -1,
    textContent: t('legal.review_heading', { employer: record.employer }),
  });
  const approve = button(t('legal.approve'), 'btn btn-primary btn-sm legal-approve', event => {
    // The second click of a double click must not approve the text that moved in.
    if (event.detail <= 1) act(record, 'approve');
  });
  approve.setAttribute('aria-describedby', 'legal-review-heading');
  const card = el('article', { className: 'card legal-review' },
    el('p', {
      className: 'legal-position',
      textContent: t('legal.position', { current: index + 1, total: pending.length }),
    }),
    heading, fullText(record), approve);
  card.dataset.id = record.id;
  if (pending.length > 1) {
    const step = delta => () => {
      currentId = pending[(index + delta + pending.length) % pending.length].id;
      render();
      root.querySelector('#legal-review-heading').focus();
    };
    card.append(' ', button(t('legal.previous'), 'btn btn-ghost btn-sm legal-previous', step(-1)),
      ' ', button(t('legal.next'), 'btn btn-ghost btn-sm legal-next', step(1)));
  }
  return card;
}

function decidedItem(record) {
  const approved = record.status === 'approved';
  const summary = el('summary', {
    textContent: t(approved ? 'legal.approved_on' : 'legal.withdrawn_on', {
      employer: record.employer,
      date: date(approved ? record.approved_at : record.withdrawn_at),
    }),
  });
  const action = approved
    ? button(t('legal.withdraw'), 'btn btn-ghost btn-sm legal-withdraw',
      () => act(record, 'withdraw'))
    // Approving again goes through the review card, so the text is read in full first.
    : button(t('legal.review_again'), 'btn btn-ghost btn-sm legal-review-again',
      () => act(record, 'review'));
  const details = el('details', {}, summary, fullText(record), action);
  details.dataset.id = record.id;
  details.style.margin = '8px 0';
  return el('li', {}, details);
}

function render() {
  const pending = records.filter(r => r.status === 'pending' || r.id === reopened);
  const decided = records.filter(r => r.status !== 'pending' && r.id !== reopened);
  if (!pending.some(r => r.id === currentId)) currentId = pending.length ? pending[0].id : null;
  const next = JSON.stringify([getLocale(), currentId, reopened, pending.length, records]);
  if (next === signature) return;
  signature = next;

  const open = new Set([...root.querySelectorAll('details[open]')].map(d => d.dataset.id));
  const active = root.contains(document.activeElement) ? document.activeElement : null;
  // A different text moved in under the focus: go to its heading, not its button.
  const swapped = active?.closest('.legal-review')
    && active.closest('.legal-review').dataset.id !== String(currentId);
  const focusKey = active && {
    id: active.closest('details')?.dataset.id,
    selector: swapped ? '#legal-review-heading' : active.id ? '#' + active.id
      : active.tagName === 'SUMMARY' ? 'summary'
        : '.' + [...active.classList].pop(),
  };

  const content = [el('h3', { id: 'legal-title', tabIndex: -1, textContent: t('legal.title') }),
    el('p', { textContent: t('legal.intro') })];
  content.push(pending.length ? reviewCard(pending)
    : el('p', { className: 'legal-empty', textContent: t('legal.none_pending') }));
  if (decided.length) {
    const heading = el('h4', { textContent: t('legal.decided_title') });
    heading.style.marginTop = '16px';
    const list = el('ul', { className: 'legal-decided' }, ...decided.map(decidedItem));
    list.style.listStyle = 'none';
    content.push(heading, list);
  }
  root.replaceChildren(...content);
  root.querySelectorAll('details').forEach(d => { d.open = open.has(d.dataset.id); });
  if (focusKey) {
    const scope = focusKey.id
      ? root.querySelector(`details[data-id="${focusKey.id}"]`) : root;
    (scope?.querySelector(focusKey.selector)
      || root.querySelector('#legal-review-heading')
      || root.querySelector('#legal-title'))?.focus();
  }
}

async function refresh() {
  try {
    records = await apiJson('/api/legal');
    if (!Array.isArray(records)) records = [];
  } catch (e) {
    console.warn('[legal] Could not load legal texts:', e);
    announce(e.message);
    return;
  }
  render();
}

async function act(record, action) {
  if (action === 'review') {
    reopened = currentId = record.id;
    render();
    root.querySelector('#legal-review-heading').focus();
    return;
  }
  if (busy) return;
  busy = true;
  let message = t(action === 'approve' ? 'legal.approved_status' : 'legal.withdrawn_status');
  try {
    await apiJson(`/api/legal/${record.id}/${action}`, {
      method: 'POST',
      body: action === 'approve' ? { text_hash: record.text_hash } : undefined,
    });
    if (reopened === record.id) reopened = null;
  } catch (e) {
    console.warn(`[legal] Could not ${action} legal text ${record.id}:`, e);
    message = e.message;
  }
  await refresh();
  busy = false;
  announce(message);
  // Focus the heading, never the next Approve button: it has not been read yet.
  if (action === 'approve') {
    (root.querySelector('#legal-review-heading') || root.querySelector('#legal-title'))?.focus();
  }
}

export function init() {
  root = document.getElementById('legal-approvals-root');
  if (!root) return;
  subscribe('needs-answer', ['legal_updated'], refresh);
}

export function load() {
  if (root) return refresh();
}

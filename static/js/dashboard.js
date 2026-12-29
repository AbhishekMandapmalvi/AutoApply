/* DASHBOARD SUMMARY - #dashboard-root (#206). One request, one number per card,
   each card opens the screen that lists what it counts. */
import { t } from './i18n.js';
import { apiJson, subscribe } from './live.js';
import { switchScreen } from './navigation.js';
import { showNewOnly } from './postings.js';
import { showThisWeek } from './applications.js';

const EVENTS = ['watchlist_updated', 'postings_updated', 'coverage_updated',
  'answers_changed', 'legal_updated', 'queue_updated', 'signin_updated'];

const scrollTo = id => document.getElementById(id)?.scrollIntoView({ block: 'start' });

// field of /api/dashboard -> [screen, what to do on the way]
const CARDS = {
  new_postings: ['postings', () => showNewOnly()],
  questions: ['needs-answer'],
  legal_texts: ['needs-answer', null, () => scrollTo('legal-approvals-root')],
  ready: ['queue'],
  needs_signin: ['queue', null, () => scrollTo('needs-signin-root')],
  applied_week: ['applications', () => showThisWeek()],
};
const STEPS = {
  add_company: () => switchScreen('watchlist'),
  add_resume: () => document.getElementById('default-resume-input')?.click(),
  answer_questions: () => switchScreen('needs-answer'),
};

let root = null;
let step = null;       // the next-step box
let stepKey = null;
let request = 0;       // drops answers that arrive out of order

function el(tag, className, parent, key) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (key) {
    node.dataset.i18n = key;
    node.textContent = t(key);
  }
  if (parent) parent.append(node);
  return node;
}

export function init() {
  root = document.getElementById('dashboard-root');
  if (!root) return;

  step = el('div', 'card dashboard-next hidden', root);
  step.setAttribute('role', 'region');
  step.setAttribute('aria-labelledby', 'dashboard-next-title');
  el('h3', '', step, 'dashboard.next.title').id = 'dashboard-next-title';
  el('p', 'dashboard-next-text', step);
  const go = el('button', 'btn btn-primary btn-sm', step);
  go.type = 'button';
  go.addEventListener('click', () => STEPS[stepKey]?.());

  const list = el('ul', 'dashboard-cards', root);
  for (const [field, [screen, before, after]] of Object.entries(CARDS)) {
    const card = el('button', 'card dashboard-card', el('li', '', list));
    card.type = 'button';
    card.dataset.field = field;
    el('span', 'dashboard-value', card).textContent = '–';
    el('span', 'dashboard-label', card, `dashboard.${field}`);
    card.addEventListener('click', () => {
      before?.();
      switchScreen(screen);
      after?.();
    });
  }
  el('p', 'dashboard-error alert-warning hidden', root).setAttribute('role', 'alert');
  subscribe('dashboard', EVENTS, load);
}

function translate(node, key) {
  node.dataset.i18n = key;
  node.textContent = t(key);
}

export async function load() {
  if (!root) return;
  const mine = ++request;
  const error = root.querySelector('.dashboard-error');
  let data;
  try {
    data = await apiJson('/api/dashboard');
  } catch (e) {
    console.warn('[dashboard] Could not load the summary:', e);
    if (mine !== request) return;
    error.textContent = e.message;
    error.classList.remove('hidden');
    return;
  }
  if (mine !== request) return;
  error.classList.add('hidden');
  for (const card of root.querySelectorAll('.dashboard-card')) {
    const value = String(data[card.dataset.field] ?? '–');
    const node = card.querySelector('.dashboard-value');
    if (node.textContent !== value) node.textContent = value;
  }
  stepKey = data.next_step in STEPS ? data.next_step : null;
  step.classList.toggle('hidden', !stepKey);
  if (stepKey) {
    translate(step.querySelector('.dashboard-next-text'), `dashboard.next.${stepKey}`);
    translate(step.querySelector('button'), `dashboard.next.${stepKey}_action`);
  }
}

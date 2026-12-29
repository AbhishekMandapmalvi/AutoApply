/* JOB PREFERENCES - #job-preferences on the Postings screen (#231).
   What every job is scored against. The filters next to it narrow the matching jobs. */
import { t } from './i18n.js';
import { apiJson } from './live.js';
import { state } from './state.js';
import { setTags } from './tag-input.js';

const TAGS = {
  'set-titles-tags': 'job_titles', 'set-locations-tags': 'locations',
  'set-include-tags': 'keywords_include', 'set-exclude-tags': 'keywords_exclude',
};
const node = id => document.getElementById(id);

function show(message, error = false) {
  node('job-preferences-message').textContent = message;
  node('job-preferences-message').classList.toggle('error', error);
}

/** Name each tag field after its label and explanation. */
function describe() {
  for (const name of ['include', 'exclude', 'blacklist']) {
    const input = document.querySelector(`#set-${name}-tags input`);
    if (!input) continue;
    input.removeAttribute('aria-label');
    input.setAttribute('aria-labelledby', `set-${name}-label`);
    input.setAttribute('aria-describedby', `set-${name}-hint`);
  }
}

async function save() {
  const score = node('set-min-score');
  score.removeAttribute('aria-invalid');
  if (score.value === '' || !score.checkValidity()) {
    score.setAttribute('aria-invalid', 'true');
    show(t('errors.min_score_range'), true);
    score.focus();
    return;
  }
  const criteria = {
    remote_only: node('set-remote').checked,
    salary_min: parseInt(node('set-salary').value, 10) || null,
  };
  for (const [id, name] of Object.entries(TAGS)) criteria[name] = state.tagInputs[id] || [];
  show('');
  try {
    await apiJson('/api/config', { method: 'PUT', body: {
      search_criteria: criteria,
      bot: { min_match_score: Number(score.value) },
      company_blacklist: state.tagInputs['set-blacklist-tags'] || [],
    } });
    show(t('postings.prefs.saved'));
  } catch (e) {
    console.warn('[job preferences] Not saved:', e);
    show(e.message, true);
  }
}

export function init() {
  node('job-preferences-save').addEventListener('click', save);
}

export async function load() {
  const config = await apiJson('/api/config');
  const criteria = config.search_criteria || {};
  for (const [id, name] of Object.entries(TAGS)) setTags(id, criteria[name] || []);
  setTags('set-blacklist-tags', config.company_blacklist || []);
  node('set-remote').checked = !!criteria.remote_only;
  node('set-salary').value = criteria.salary_min || '';
  node('set-min-score').value = config.bot?.min_match_score ?? 75;
  describe();
  show('');
}

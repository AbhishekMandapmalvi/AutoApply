/* ═══════════════════════════════════════════════════════════════
   WIZARD
   ═══════════════════════════════════════════════════════════════ */
import { state } from './state.js';
import { escHtml } from './helpers.js';
import { showApp } from './navigation.js';
import { addTagFromInput } from './tag-input.js';
import { t } from './i18n.js';
import { apiJson } from './live.js';

// Contact details, wanted jobs, resume, done. Everything else is asked where it is used.
const LAST_STEP = 3;
const REQUIRED = ['wiz-first-name', 'wiz-last-name', 'wiz-email'];
const TAGS = ['titles', 'locations'];

const field = id => document.getElementById(id);
const text = id => field(id).value.trim();
const tags = name => state.tagInputs[`wiz-${name}-tags`] || [];
const tagInput = name => document.querySelector(`#wiz-${name}-tags input`);

export function showWizard() {
  field('wizard-overlay').classList.remove('hidden');
  field('navbar').classList.add('hidden');
  field('app-screens').classList.add('hidden');

  for (const name of TAGS) {
    const input = tagInput(name);
    input.removeAttribute('aria-label');
    input.setAttribute('aria-labelledby', `wiz-${name}-label`);
    input.setAttribute('aria-describedby', `wiz-${name}-hint`);
  }
  field('wizard-progress').replaceChildren(...Array.from({ length: LAST_STEP + 1 }, () => {
    const dot = document.createElement('div');
    dot.className = 'step-dot';
    return dot;
  }));
  setWizardStep(0);
}

function setWizardStep(n) {
  state.wizardStep = n;
  document.querySelectorAll('.wizard-step').forEach(
    s => s.classList.toggle('active', s.dataset.step === String(n)));
  field('wizard-progress').setAttribute('aria-valuenow', n + 1);
  document.querySelectorAll('.wizard-progress .step-dot').forEach((d, i) => {
    d.classList.toggle('done', i < n);
    d.classList.toggle('active', i === n);
  });
  if (n === LAST_STEP) buildWizardSummary();
  // The button that was pressed is hidden now: go on from the top of the new step.
  document.querySelector('.wizard-step.active h2').focus();
}

export function wizardNext() {
  if (state.wizardStep === 0) {
    const wrong = REQUIRED.map(field).find(input => {
      input.value = input.value.trim();
      return !input.checkValidity();
    });
    if (wrong) {
      wrong.reportValidity();
      return;
    }
  }
  // Text typed but not added counts too.
  if (state.wizardStep === 1) TAGS.forEach(name => addTagFromInput(`wiz-${name}-tags`));
  if (state.wizardStep < LAST_STEP) setWizardStep(state.wizardStep + 1);
}

export function wizardPrev() {
  if (state.wizardStep > 0) setWizardStep(state.wizardStep - 1);
}

function buildWizardSummary() {
  field('wizard-error').textContent = '';
  const list = values => values.join(', ') || t('wizard.none');
  const rows = {
    name: `${text('wiz-first-name')} ${text('wiz-last-name')}`,
    email: text('wiz-email'),
    location: ['wiz-city', 'wiz-state', 'wiz-country'].map(text).filter(Boolean).join(', ')
      || t('wizard.not_set'),
    titles: list(tags('titles')),
    locations: list(tags('locations')),
    remote: t(field('wiz-remote').checked ? 'wizard.yes' : 'wizard.no'),
    resume: state.wizardData.resume_file?.name || t('wizard.skipped'),
  };
  field('wizard-summary').innerHTML = Object.entries(rows).map(([key, value]) =>
    `<div><strong>${t(`wizard.summary_${key}`)}</strong> ${escHtml(value)}</div>`).join('');
}

export async function wizardFinish() {
  const button = field('wizard-finish');
  if (button.disabled) return;
  button.disabled = true;
  field('wizard-error').textContent = '';
  try {
    await apiJson('/api/config', { method: 'PUT', body: {
      profile: {
        first_name: text('wiz-first-name'),
        last_name: text('wiz-last-name'),
        email: text('wiz-email'),
        phone_country_code: text('wiz-phone-code'),
        phone: text('wiz-phone'),
        city: text('wiz-city'),
        state: text('wiz-state'),
        zip_code: text('wiz-zip'),
        country: text('wiz-country'),
        bio: '',
        linkedin_url: text('wiz-linkedin'),
      },
      search_criteria: {
        job_titles: tags('titles'),
        locations: tags('locations'),
        remote_only: field('wiz-remote').checked,
      },
    } });
  } catch (e) {
    console.warn('Could not save config:', e);
    field('wizard-error').textContent = t('wizard.save_failed', { reason: e.message });
    button.disabled = false;
    button.focus();
    return;
  }

  // Upload resume if present
  if (state.wizardData.resume_file) {
    try {
      const fd = new FormData();
      fd.append('file', state.wizardData.resume_file);
      await apiJson('/api/resume', { method: 'POST', body: fd });
    } catch (e) {
      console.warn('Could not upload resume:', e);
      alert(t('wizard.resume_failed', { reason: e.message }));
    }
  }

  showApp();
}

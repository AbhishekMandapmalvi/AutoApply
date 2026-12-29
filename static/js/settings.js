/* ═══════════════════════════════════════════════════════════════
   SETTINGS
   ═══════════════════════════════════════════════════════════════ */
import { state } from './state.js';
import { t, getLocale, setLocale } from './i18n.js';
import { updateAIIndicators } from './ai-status.js';

const LLM_DEFAULT_MODELS = {
  anthropic: 'claude-sonnet-4-20250514',
  openai: 'gpt-4o',
  google: 'gemini-2.0-flash',
  deepseek: 'deepseek-chat',
};

/** Human-readable names for locale codes (FR-134). */
const LOCALE_NAMES = {
  en: 'English',
  es: 'Español',
  fr: 'Français',
  de: 'Deutsch',
  pt: 'Português',
  ja: '日本語',
  zh: '中文',
  ko: '한국어',
};

export async function loadSettings() {
  try {
    const res = await fetch('/api/config');
    const cfg = await res.json();
    const p = cfg.profile || {};

    document.getElementById('set-bio').value = p.bio || '';

    // LLM config
    const llm = cfg.llm || {};
    document.getElementById('set-llm-provider').value = llm.provider || '';
    document.getElementById('set-llm-model').value    = llm.model || '';
    document.getElementById('set-llm-api-key').value  = llm.api_key || '';
    onLLMProviderChange();

    document.getElementById('set-polls-per-day').value = cfg.monitor?.polls_per_day ?? 4;

    _loadLocaleDropdown();
  } catch { }
}

/** Show why nothing was saved; an empty message clears it. */
function _showSaveError(message) {
  document.getElementById('settings-error-msg').textContent = message;
}

/** Populate locale dropdown from GET /api/locales (FR-131). */
async function _loadLocaleDropdown() {
  const sel = document.getElementById('set-locale');
  if (!sel) return;
  try {
    const res = await fetch('/api/locales');
    const data = await res.json();
    sel.innerHTML = '';
    for (const code of data.available || []) {
      const opt = document.createElement('option');
      opt.value = code;
      opt.textContent = LOCALE_NAMES[code] || code;
      sel.appendChild(opt);
    }
    sel.value = getLocale();
  } catch {
    // If endpoint unavailable, show current locale only
    sel.innerHTML = `<option value="${getLocale()}">${LOCALE_NAMES[getLocale()] || getLocale()}</option>`;
  }
}

/** Handle locale dropdown change (FR-131, FR-132, FR-133). */
export async function onLocaleChange() {
  const sel = document.getElementById('set-locale');
  if (!sel) return;
  await setLocale(sel.value);
}

export async function saveSettings() {
  _showSaveError('');
  const polls = document.getElementById('set-polls-per-day');
  polls.removeAttribute('aria-invalid');
  if (polls.value === '' || !polls.checkValidity()) {
    polls.setAttribute('aria-invalid', 'true');
    _showSaveError(t('errors.polls_range'));
    polls.focus();
    return;
  }

  const config = {
    profile: { bio: document.getElementById('set-bio').value },
    llm: {
      provider: document.getElementById('set-llm-provider').value,
      api_key:  document.getElementById('set-llm-api-key').value,
      model:    document.getElementById('set-llm-model').value,
    },
    monitor: { polls_per_day: Number(polls.value) },
  };

  try {
    const res = await fetch('/api/config', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(config),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      _showSaveError(data.error || t('settings.save_error'));
      return;
    }

    // Refresh AI availability indicator after config change
    try {
      const statusRes = await fetch('/api/setup/status');
      const statusData = await statusRes.json();
      state.aiAvailable = !!statusData.ai_available;
      updateAIIndicators();
      const banner = document.getElementById('ai-warning-banner');
      if (banner) banner.classList.toggle('hidden', state.aiAvailable);
    } catch { /* non-critical */ }

    const msg = document.getElementById('settings-saved-msg');
    msg.classList.remove('hidden');
    setTimeout(() => msg.classList.add('hidden'), 2500);
  } catch {
    alert(t('settings.save_error'));
  }
}

// ---------------------------------------------------------------------------
// Default Resume
// ---------------------------------------------------------------------------

export async function uploadDefaultResume(input) {
  const file = input.files?.[0];
  if (!file) return;
  const form = new FormData();
  form.append('file', file);
  try {
    const res = await fetch('/api/config/default-resume', { method: 'POST', body: form });
    const data = await res.json();
    if (data.success) {
      _updateDefaultResumeUI(data.filename);
    } else {
      alert(data.error || 'Upload failed');
    }
  } catch (e) {
    console.warn('Default resume upload failed:', e);
  }
  input.value = '';
}

export async function removeDefaultResume() {
  try {
    await fetch('/api/config/default-resume', { method: 'DELETE' });
    _updateDefaultResumeUI(null);
  } catch (e) {
    console.warn('Default resume remove failed:', e);
  }
}

export async function loadDefaultResume() {
  try {
    const res = await fetch('/api/config/default-resume');
    const data = await res.json();
    _updateDefaultResumeUI(data.filename);
  } catch { }
}

function _updateDefaultResumeUI(filename) {
  const nameEl = document.getElementById('default-resume-name');
  const removeBtn = document.getElementById('btn-remove-default-resume');
  if (nameEl) {
    if (filename) delete nameEl.dataset.i18n;
    else nameEl.dataset.i18n = 'settings.no_default_resume';
    nameEl.textContent = filename || t('settings.no_default_resume');
  }
  if (removeBtn) removeBtn.classList.toggle('hidden', !filename);
}

export function onLLMProviderChange() {
  const provider = document.getElementById('set-llm-provider').value;
  const modelInput = document.getElementById('set-llm-model');
  if (provider && !modelInput.value) {
    modelInput.placeholder = LLM_DEFAULT_MODELS[provider] || '';
  }
  document.getElementById('llm-key-status').textContent = '';
}

export async function validateLLMKey() {
  const provider = document.getElementById('set-llm-provider').value;
  const apiKey   = document.getElementById('set-llm-api-key').value;
  const model    = document.getElementById('set-llm-model').value;
  const status   = document.getElementById('llm-key-status');
  const btn      = document.getElementById('btn-validate-key');

  if (!provider) { status.textContent = t('settings.select_provider'); status.style.color = '#f87171'; return; }
  if (!apiKey)   { status.textContent = t('settings.enter_api_key'); status.style.color = '#f87171'; return; }

  btn.disabled = true;
  btn.textContent = t('settings.validating');
  status.textContent = '';

  try {
    const res = await fetch('/api/ai/validate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ provider, api_key: apiKey, model: model || undefined }),
    });
    const data = await res.json();
    if (data.valid) {
      status.textContent = t('settings.key_valid');
      status.style.color = '#34d399';
      // Auto-save the validated key so it persists immediately
      try {
        await fetch('/api/config', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ llm: { provider, api_key: apiKey, model: model || '' } }),
        });
        state.aiAvailable = true;
        updateAIIndicators();
        const banner = document.getElementById('ai-warning-banner');
        if (banner) banner.classList.toggle('hidden', true);
      } catch { /* save failed silently — user can still use main Save */ }
    } else {
      status.textContent = t('settings.key_invalid');
      status.style.color = '#f87171';
    }
  } catch {
    status.textContent = t('settings.validation_failed');
    status.style.color = '#f87171';
  } finally {
    btn.disabled = false;
    btn.textContent = t('button.validate');
  }
}

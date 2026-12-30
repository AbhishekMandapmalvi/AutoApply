/* ═══════════════════════════════════════════════════════════════
   SETTINGS
   ═══════════════════════════════════════════════════════════════ */
import { t, getLocale, setLocale } from './i18n.js';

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

    const msg = document.getElementById('settings-saved-msg');
    msg.classList.remove('hidden');
    setTimeout(() => msg.classList.add('hidden'), 2500);
  } catch {
    alert(t('settings.save_error'));
  }
}

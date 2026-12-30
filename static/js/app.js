/* ═══════════════════════════════════════════════════════════════
   APP — Entry Point
   ═══════════════════════════════════════════════════════════════ */

// Auth must run first (patches window.fetch)
import './auth.js';

import { t, getLocale, setLocale, onReady } from './i18n.js';
import { state } from './state.js';
import { initSocket } from './socket.js';
import { initTagInputs, addTag, addTagFromInput, removeTag } from './tag-input.js';
import { initFileUpload } from './file-upload.js';
import { initNavTabs, showApp, switchScreen, initScreens } from './navigation.js';
import { showWizard, setWizardStep, wizardNext, wizardPrev, wizardFinish } from './wizard.js';
import { debounceSearch, loadApplications, goAppPage, updateAppStatus, updateAppNotes, viewApplicationDetail, updateDetailStatus, saveDetailNotes, exportCSV, downloadApplicationResume, toggleDescription } from './applications.js';
import { loadSettings, saveSettings, onLocaleChange } from './settings.js';
import { closeModal } from './modals.js';
import { switchAnalyticsPeriod } from './analytics.js';

// ── Expose globals for inline onclick handlers in HTML ──────────
// These are used by onclick attributes in the HTML template.
// As modules have their own scope, we must attach them to window.
window.setWizardStep = setWizardStep;
window.wizardNext = wizardNext;
window.wizardPrev = wizardPrev;
window.wizardFinish = wizardFinish;
window.addTag = addTag;
window.addTagFromInput = addTagFromInput;
window.removeTag = removeTag;
window.debounceSearch = debounceSearch;
window.loadApplications = loadApplications;
window.goAppPage = goAppPage;
window.updateAppStatus = updateAppStatus;
window.updateAppNotes = updateAppNotes;
window.viewApplicationDetail = viewApplicationDetail;
window.updateDetailStatus = updateDetailStatus;
window.saveDetailNotes = saveDetailNotes;
window.exportCSV = exportCSV;
window.saveSettings = saveSettings;
window.onLocaleChange = onLocaleChange;
window.closeModal = closeModal;
window.switchAnalyticsPeriod = switchAnalyticsPeriod;
window.switchScreen = switchScreen;
window.showScreen = switchScreen;
window.t = t;
window.getLocale = getLocale;
window.setLocale = setLocale;

/* ═══════════════════════════════════════════════════════════════
   ACCESSIBILITY — Event delegation for keyboard support
   ═══════════════════════════════════════════════════════════════ */
function initAccessibility() {
  // Clickable table rows: Enter/Space opens detail view
  document.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') {
      const row = e.target.closest('tr.clickable-row');
      if (row && !e.target.closest('.no-row-click')) {
        e.preventDefault();
        const id = row.dataset.appId;
        if (id) viewApplicationDetail(id);
      }
    }
  });

  // Event delegation for dynamically rendered buttons (status, notes, pagination)
  document.addEventListener('click', e => {
    // Saved resume and job description
    const resumeBtn = e.target.closest('[data-resume-id]');
    if (resumeBtn) { downloadApplicationResume(resumeBtn); return; }
    const descriptionBtn = e.target.closest('[data-description-id]');
    if (descriptionBtn) { toggleDescription(descriptionBtn); return; }

    // Pagination
    const pageBtn = e.target.closest('[data-page]');
    if (pageBtn && !pageBtn.disabled) { goAppPage(parseInt(pageBtn.dataset.page, 10)); return; }

    // Clickable row
    const row = e.target.closest('tr.clickable-row');
    if (row && !e.target.closest('.no-row-click')) {
      viewApplicationDetail(row.dataset.appId);
      return;
    }

    // Detail modal: save notes
    const saveNotesBtn = e.target.closest('[data-save-notes-id]');
    if (saveNotesBtn) { saveDetailNotes(saveNotesBtn.dataset.saveNotesId); return; }
  });

  // Status change via event delegation
  document.addEventListener('change', e => {
    const statusSelect = e.target.closest('[data-status-id]');
    if (statusSelect) { updateAppStatus(statusSelect.dataset.statusId, statusSelect.value); return; }

    const detailStatusSelect = e.target.closest('[data-detail-status-id]');
    if (detailStatusSelect) { updateDetailStatus(detailStatusSelect.dataset.detailStatusId); return; }
  });

  // Notes blur save via event delegation
  document.addEventListener('blur', e => {
    const notesInput = e.target.closest('[data-notes-id]');
    if (notesInput) { updateAppNotes(notesInput.dataset.notesId, notesInput.value); }
  }, true);
}

/* ═══════════════════════════════════════════════════════════════
   INITIALIZATION
   ═══════════════════════════════════════════════════════════════ */
document.addEventListener('DOMContentLoaded', async () => {
  initTagInputs();
  initNavTabs();
  initFileUpload();
  initSocket();
  initAccessibility();

  // Screen modules build translated markup, so wait for the locale (bounded, in
  // case no locale file can be loaded at all).
  await new Promise(resolve => { onReady(resolve); setTimeout(resolve, 3000); });
  initScreens();

  try {
    const res = await fetch('/api/setup/status');
    const data = await res.json();
    if (data.is_first_run) {
      showWizard();
    } else {
      showApp();
    }
  } catch (e) {
    console.warn('Could not reach setup API, showing app:', e);
    showApp();
  }
});

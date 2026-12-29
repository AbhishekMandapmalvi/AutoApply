/* ═══════════════════════════════════════════════════════════════
   NAV TABS — with ARIA tablist keyboard navigation (WCAG 2.1 §2.1.1)
   ═══════════════════════════════════════════════════════════════ */
import { state } from './state.js';
import { loadFeedHistory } from './feed.js';
import { loadApplications } from './applications.js';
import { loadProfileFiles } from './profile.js';
import { loadAnalytics } from './analytics.js';
import { loadResumes } from './resumes.js';
import { loadKnowledgeBase } from './knowledge-base.js';
import { loadSettings, loadApplyMode, loadDefaultResume } from './settings.js';
import * as monitorControl from './monitor-control.js';
import * as watchlist from './watchlist.js';
import * as platformSplit from './platform-split.js';
import * as postings from './postings.js';
import * as needsAnswer from './needs-answer.js';
import * as legalApprovals from './legal-approvals.js';
import * as storedInfo from './stored-info.js';
import * as readyQueue from './ready-queue.js';
import * as needsSignin from './needs-signin.js';
import * as approveAll from './approve-all.js';
import * as signinPanel from './signin-panel.js';

// Modules with their own init()/load(), by screen (TASK-032, SAD section 8).
const SCREEN_MODULES = {
  dashboard: [monitorControl],
  watchlist: [watchlist, platformSplit],
  postings: [postings],
  'needs-answer': [needsAnswer, legalApprovals],
  'stored-info': [storedInfo],
  queue: [readyQueue, needsSignin, approveAll],
  signin: [signinPanel],
};
let screensReady = false;

// One failing module must not stop the others or the navigation.
async function callModule(mod, name) {
  try {
    await mod[name]();
  } catch (e) {
    console.warn(`[screens] ${name}() failed:`, e);
  }
}

/** Run every module's init() once, after translations are loaded. */
export function initScreens() {
  if (screensReady) return;
  screensReady = true;
  Object.values(SCREEN_MODULES).flat().forEach(mod => callModule(mod, 'init'));
  document.documentElement.dataset.screensReady = 'true';
}

export function initNavTabs() {
  const tabs = document.querySelectorAll('#navbar .nav-tabs a[role="tab"]');
  tabs.forEach(a => {
    a.addEventListener('click', () => switchScreen(a.dataset.screen));
    a.addEventListener('keydown', e => {
      const tabArr = [...tabs];
      const idx = tabArr.indexOf(a);
      let newIdx = -1;
      if (e.key === 'ArrowRight') newIdx = (idx + 1) % tabArr.length;
      else if (e.key === 'ArrowLeft') newIdx = (idx - 1 + tabArr.length) % tabArr.length;
      else if (e.key === 'Home') newIdx = 0;
      else if (e.key === 'End') newIdx = tabArr.length - 1;
      if (newIdx >= 0) {
        e.preventDefault();
        tabArr[newIdx].focus();
        switchScreen(tabArr[newIdx].dataset.screen);
      }
    });
  });
}

export function switchScreen(name) {
  state.currentScreen = name;
  document.querySelectorAll('#navbar .nav-tabs a[role="tab"]').forEach(a => {
    const isActive = a.dataset.screen === name;
    a.classList.toggle('active', isActive);
    a.setAttribute('aria-selected', isActive ? 'true' : 'false');
    a.tabIndex = isActive ? 0 : -1;
  });
  document.querySelectorAll('.screen').forEach(s => s.classList.add('hidden'));
  const el = document.getElementById('screen-' + name);
  if (el) el.classList.remove('hidden');

  // Load data for the screen
  if (name === 'dashboard') { loadFeedHistory(); loadApplyMode(); loadDefaultResume(); }
  if (name === 'applications') loadApplications();
  if (name === 'profile') loadProfileFiles();
  if (name === 'analytics') loadAnalytics();
  if (name === 'resumes') loadResumes();
  if (name === 'knowledge-base') loadKnowledgeBase();
  if (name === 'settings') loadSettings();
  if (screensReady) (SCREEN_MODULES[name] || []).forEach(mod => callModule(mod, 'load'));
}

export function showApp() {
  document.getElementById('wizard-overlay').classList.add('hidden');
  document.getElementById('navbar').classList.remove('hidden');
  document.getElementById('app-screens').classList.remove('hidden');
  switchScreen('dashboard');
}

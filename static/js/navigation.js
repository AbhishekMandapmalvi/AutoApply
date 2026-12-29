/* ═══════════════════════════════════════════════════════════════
   NAV TABS — with ARIA tablist keyboard navigation (WCAG 2.1 §2.1.1)
   ═══════════════════════════════════════════════════════════════ */
import { state } from './state.js';
import { loadApplications } from './applications.js';
import { loadProfileFiles } from './profile.js';
import { loadAnalytics } from './analytics.js';
import { loadResumes } from './resumes.js';
import { loadKnowledgeBase } from './knowledge-base.js';
import { loadSettings, loadDefaultResume } from './settings.js';
import * as monitorControl from './monitor-control.js';
import * as watchlist from './watchlist.js';
import * as platformSplit from './platform-split.js';
import * as postings from './postings.js';
import * as jobPreferences from './job-preferences.js';
import * as needsAnswer from './needs-answer.js';
import * as legalApprovals from './legal-approvals.js';
import * as storedInfo from './stored-info.js';
import * as readyQueue from './ready-queue.js';
import * as needsSignin from './needs-signin.js';
import * as signinPanel from './signin-panel.js';
import * as dashboard from './dashboard.js';

// Modules with their own init()/load(), by screen (TASK-032, SAD section 8).
const SCREEN_MODULES = {
  dashboard: [dashboard, monitorControl],
  watchlist: [watchlist, platformSplit],
  postings: [postings, jobPreferences],
  'needs-answer': [needsAnswer, legalApprovals],
  'stored-info': [storedInfo],
  queue: [readyQueue, needsSignin],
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

const TABS = '#navbar .nav-tabs a[role="tab"]';

/** Open or close the "More" list. */
function setMore(open) {
  document.getElementById('nav-more-btn').setAttribute('aria-expanded', String(open));
  document.getElementById('nav-more-list').classList.toggle('hidden', !open);
}

// Arrow keys, Home and End move within `items`; returns the newly focused one.
function arrowTo(event, items, current, forward, back) {
  let index = -1;
  if (event.key === forward) index = (current + 1) % items.length;
  else if (event.key === back) index = (current - 1 + items.length) % items.length;
  else if (event.key === 'Home') index = 0;
  else if (event.key === 'End') index = items.length - 1;
  if (index < 0) return null;
  event.preventDefault();
  items[index].focus();
  return items[index];
}

function initMoreMenu() {
  const box = document.querySelector('#navbar .nav-more');
  const toggle = document.getElementById('nav-more-btn');
  const links = [...box.querySelectorAll('a[data-screen]')];
  const isOpen = () => toggle.getAttribute('aria-expanded') === 'true';

  toggle.addEventListener('click', () => setMore(!isOpen()));
  links.forEach(a => a.addEventListener('click', e => {
    e.preventDefault();
    setMore(false);
    switchScreen(a.dataset.screen);
    toggle.focus();
  }));
  box.addEventListener('keydown', e => {
    if (e.key === 'Escape' && isOpen()) {
      setMore(false);
      toggle.focus();
    } else if (e.target === toggle && e.key === 'ArrowDown') {
      e.preventDefault();
      setMore(true);
      links[0].focus();
    } else if (links.includes(e.target)) {
      arrowTo(e, links, links.indexOf(e.target), 'ArrowDown', 'ArrowUp');
    }
  });
  box.addEventListener('focusout', e => {
    if (e.relatedTarget && !box.contains(e.relatedTarget)) setMore(false);
  });
  document.addEventListener('click', e => {
    if (!box.contains(e.target)) setMore(false);
  });
}

export function initNavTabs() {
  const tabs = [...document.querySelectorAll(TABS)];
  tabs.forEach(a => {
    a.addEventListener('click', () => switchScreen(a.dataset.screen));
    a.addEventListener('keydown', e => {
      const next = arrowTo(e, tabs, tabs.indexOf(a), 'ArrowRight', 'ArrowLeft');
      if (next) switchScreen(next.dataset.screen);
      else if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        switchScreen(a.dataset.screen);
      }
    });
  });
  initMoreMenu();
}

export function switchScreen(name) {
  state.currentScreen = name;
  const tabs = [...document.querySelectorAll(TABS)];
  tabs.forEach(a => {
    const isActive = a.dataset.screen === name;
    a.classList.toggle('active', isActive);
    a.setAttribute('aria-selected', isActive ? 'true' : 'false');
    a.tabIndex = isActive ? 0 : -1;
  });
  // The tab list stays reachable by keyboard while a "More" screen is shown.
  if (!tabs.some(a => a.tabIndex === 0)) tabs[0].tabIndex = 0;
  let inMore = false;
  document.querySelectorAll('#nav-more-list a[data-screen]').forEach(a => {
    const isActive = a.dataset.screen === name;
    inMore = inMore || isActive;
    a.classList.toggle('active', isActive);
    if (isActive) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
  document.getElementById('nav-more-btn').classList.toggle('active', inMore);
  document.querySelectorAll('.screen').forEach(s => s.classList.add('hidden'));
  const el = document.getElementById('screen-' + name);
  if (el) el.classList.remove('hidden');

  // Load data for the screen
  if (name === 'dashboard') loadDefaultResume();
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

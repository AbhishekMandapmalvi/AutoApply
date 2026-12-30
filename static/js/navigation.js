/* ═══════════════════════════════════════════════════════════════
   NAV TABS — with ARIA tablist keyboard navigation (WCAG 2.1 §2.1.1)
   ═══════════════════════════════════════════════════════════════ */
import { t } from './i18n.js';
import { state } from './state.js';
import { loadApplications } from './applications.js';
import { loadProfileFiles } from './profile.js';
import { loadAnalytics } from './analytics.js';
import { loadResumes } from './resumes.js';
import { loadKnowledgeBase } from './knowledge-base.js';
import { loadSettings } from './settings.js';
import * as monitorControl from './monitor-control.js';
import * as watchlist from './watchlist.js';
import * as platformSplit from './platform-split.js';
import * as postings from './postings.js';
import * as jobPreferences from './job-preferences.js';
import * as needsAnswer from './needs-answer.js';
import * as legalApprovals from './legal-approvals.js';
import * as storedInfo from './stored-info.js';
import * as resume from './resume.js';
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
  resume: [resume],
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

// Tabs with two views: tab -> [screen, label]. The first view has the tab's name.
const VIEWS = {
  postings: [['postings', 'common.nav.postings'], ['watchlist', 'common.nav.watchlist']],
  'stored-info': [['stored-info', 'common.nav.details'], ['resume', 'common.nav.resume']],
};

/** The tab that shows a screen; a screen outside the tabs is its own. */
function tabOf(screen) {
  return Object.keys(VIEWS).find(tab => VIEWS[tab].some(([view]) => view === screen)) || screen;
}

function selectTab(node, on) {
  node.classList.toggle('active', on);
  node.setAttribute('aria-selected', String(on));
  node.tabIndex = on ? 0 : -1;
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

/** Click, arrow keys, Home, End, Enter and Space on the tabs of one list. */
function wireTabs(tabs) {
  tabs.forEach(tab => {
    tab.addEventListener('click', () => switchScreen(tab.dataset.screen));
    tab.addEventListener('keydown', e => {
      const next = arrowTo(e, tabs, tabs.indexOf(tab), 'ArrowRight', 'ArrowLeft');
      if (next) switchScreen(next.dataset.screen);
      else if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        switchScreen(tab.dataset.screen);
      }
    });
  });
}

/** The switch between the views of the open tab. It stays in place while they change. */
function showViews(tab, name) {
  const box = document.getElementById('view-switch');
  const views = VIEWS[tab] || [];
  box.classList.toggle('hidden', !views.length);
  if (box.dataset.tab !== tab) {
    box.dataset.tab = tab;
    box.replaceChildren(...views.map(([screen, key]) => {
      const node = document.createElement('button');
      node.type = 'button';
      node.setAttribute('role', 'tab');
      node.setAttribute('aria-controls', `screen-${screen}`);
      node.dataset.screen = screen;
      node.dataset.i18n = key;
      return node;
    }));
    wireTabs([...box.children]);
  }
  const title = document.querySelector(`${TABS}[data-screen="${tab}"]`);
  if (title && views.length) {
    title.id = `nav-tab-${tab}`;
    box.setAttribute('aria-labelledby', title.id);
  }
  [...box.children].forEach(node => {
    node.textContent = t(node.dataset.i18n);
    selectTab(node, node.dataset.screen === name);
  });
}

export function initNavTabs() {
  wireTabs([...document.querySelectorAll(TABS)]);
  document.getElementById('nav-settings').addEventListener('click', () => switchScreen('settings'));
}

export function switchScreen(name) {
  state.currentScreen = name;
  const tab = tabOf(name);
  const tabs = [...document.querySelectorAll(TABS)];
  tabs.forEach(a => selectTab(a, a.dataset.screen === tab));
  // The tab list stays reachable by keyboard while a screen outside it is shown.
  if (!tabs.some(a => a.tabIndex === 0)) tabs[0].tabIndex = 0;
  const settings = document.getElementById('nav-settings');
  settings.classList.toggle('active', name === 'settings');
  if (name === 'settings') settings.setAttribute('aria-current', 'page');
  else settings.removeAttribute('aria-current');
  showViews(tab, name);
  document.querySelectorAll('.screen').forEach(s => s.classList.add('hidden'));
  const el = document.getElementById('screen-' + name);
  if (el) el.classList.remove('hidden');

  // Load data for the screen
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

/* ═══════════════════════════════════════════════════════════════
   SOCKET.IO
   ═══════════════════════════════════════════════════════════════ */
import { state } from './state.js';
import { updateBotUI, renderStats } from './bot-control.js';
import { addFeedItem, syncFeed } from './feed.js';
import { showReviewCard, hideReviewCard } from './review.js';
import { showLoginGateModal, hideLoginGateModal } from './login-gate.js';
import { updateAIIndicators } from './ai-status.js';
import { t } from './i18n.js';
import { bindSocket } from './live.js';

// Polling runs only while the socket is down. /api/bot/* allows 10 requests a
// minute and the user's clicks share it: 15 s uses 4 of them.
export const POLL_INTERVAL_MS = 15000;

let connected = false;
let offline = false;   // true once the disconnected indicator is up
let pollTimer = null;
let polling = false;
let shownReview = null;
let shownLogin = null;

export function initSocket() {
  // Poll from the start: a blocked socket may take long to report an error
  startPolling();
  try {
    const socket = io({ auth: { token: window.__apiToken || '' } });
    socket.on('connect', handleConnect);
    socket.on('disconnect', goOffline);
    socket.on('connect_error', goOffline);
    socket.on('bot_status', handleBotStatus);
    socket.on('feed_event', handleFeedEvent);
    bindSocket(socket);
  } catch (e) {
    console.warn('[socket] Could not connect:', e);
    goOffline();
    poll();
  }
}

function handleConnect() {
  console.log('[socket] connected');
  connected = true;
  clearInterval(pollTimer);
  pollTimer = null;
  // The server pushes status on connect; only the feed needs catching up
  if (offline) syncFeed().catch(e => console.warn('[socket] Feed catch-up failed:', e));
  offline = false;
  setIndicator(false);
}

function goOffline() {
  connected = false;
  offline = true;
  setIndicator(true);
  startPolling();
}

function startPolling() {
  if (!pollTimer) pollTimer = setInterval(poll, POLL_INTERVAL_MS);
}

async function poll() {
  if (polling) return;
  polling = true;
  try {
    const res = await fetch('/api/bot/status');
    if (res.ok) {
      const data = await res.json();
      // The socket may have reconnected meanwhile with newer state
      if (!connected) handleBotStatus(data);
    }
    await syncFeed();
  } catch (e) {
    console.warn('[socket] Status poll failed:', e);
  } finally {
    polling = false;
  }
}

function setIndicator(show) {
  let el = document.getElementById('live-updates-indicator');
  if (!el) {
    if (!show) return;
    el = document.createElement('div');
    el.id = 'live-updates-indicator';
    el.className = 'alert-warning';
    el.setAttribute('role', 'status');
    el.setAttribute('data-i18n', 'feed.live_disconnected');
    el.textContent = t('feed.live_disconnected');
    document.getElementById('app-screens').prepend(el);
  }
  el.classList.toggle('hidden', !show);
}

// Show a prompt once: re-rendering it would discard what the user has typed
function presentReview(review) {
  const key = [review.job_title, review.company, review.apply_url].join('|');
  const card = document.getElementById('review-card');
  if (key === shownReview && !card.classList.contains('hidden')) return;
  shownReview = key;
  showReviewCard(review);
}

function presentLogin(ctx) {
  const key = [ctx.domain, ctx.url].join('|');
  const modal = document.getElementById('modal-login-gate');
  if (key === shownLogin && !modal.classList.contains('hidden')) return;
  shownLogin = key;
  showLoginGateModal(ctx);
}

function handleBotStatus(data) {
  if (data.status) updateBotUI(data.status);
  // Sync stats from server (backend sends flat fields)
  if (typeof data.jobs_found_today === 'number') state.stats.found = data.jobs_found_today;
  if (typeof data.applied_today === 'number')    state.stats.applied = data.applied_today;
  if (typeof data.errors_today === 'number')     state.stats.errors = data.errors_today;
  renderStats();
  if (typeof data.ai_available === 'boolean') {
    state.aiAvailable = data.ai_available;
    updateAIIndicators();
    const banner = document.getElementById('ai-warning-banner');
    if (banner) banner.classList.toggle('hidden', state.aiAvailable);
  }
  // Show the pending review (recovers a missed event), else hide the card
  if (data.awaiting_review === true && data.review_context) {
    presentReview(data.review_context);
  } else if (data.awaiting_review === false) {
    hideReviewCard();
  }
  // Show/hide login gate modal (FR-089)
  if (data.awaiting_login === true && data.login_context) {
    presentLogin(data.login_context);
  } else if (data.awaiting_login === false) {
    hideLoginGateModal();
  }
}

function handleFeedEvent(evt) {
  // An item polling already delivered is already in the polled counters
  if (addFeedItem(evt)) {
    if (evt.type === 'FOUND')   state.stats.found++;
    if (evt.type === 'APPLIED') state.stats.applied++;
    if (evt.type === 'ERROR' || evt.type === 'CAPTCHA') state.stats.errors++;
    renderStats();
  }

  // Show review card when REVIEW event arrives
  if (evt.type === 'REVIEW') {
    presentReview(evt);
  }
  // Show login gate modal when LOGIN_REQUIRED event arrives (FR-089)
  if (evt.type === 'LOGIN_REQUIRED') {
    presentLogin({ domain: evt.domain, portal_type: evt.portal_type, url: evt.apply_url });
  }
  // Hide review card on APPLIED, SKIPPED, or ERROR for the same job
  if (['APPLIED', 'SKIPPED', 'ERROR'].includes(evt.type)) {
    hideReviewCard();
    hideLoginGateModal();
  }
}

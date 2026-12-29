/* ═══════════════════════════════════════════════════════════════
   SOCKET.IO
   ═══════════════════════════════════════════════════════════════ */
import { t } from './i18n.js';
import { bindSocket } from './live.js';

// Screens refresh on their own timers (see live.js), so a lost connection only
// needs to be shown.
export function initSocket() {
  try {
    const socket = io({ auth: { token: window.__apiToken || '' } });
    socket.on('connect', () => setIndicator(false));
    socket.on('disconnect', () => setIndicator(true));
    socket.on('connect_error', () => setIndicator(true));
    bindSocket(socket);
  } catch (e) {
    console.warn('[socket] Could not connect:', e);
    setIndicator(true);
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

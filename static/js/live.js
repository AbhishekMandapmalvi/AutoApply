/* ═══════════════════════════════════════════════════════════════
   LIVE — server events, visible-screen refresh and JSON fetch
   (TASK-032, SAD section 8)
   ═══════════════════════════════════════════════════════════════ */
import { t } from './i18n.js';

// SAD section 7. A client treats any of these as "refetch now".
const SERVER_EVENTS = [
  'watchlist_updated', 'postings_updated', 'monitor_status', 'coverage_updated',
  'answers_changed', 'legal_updated', 'queue_updated',
];

const handlers = new Map();   // event name -> [handler]
const bound = new Set();
let socket = null;

function dispatch(name, payload) {
  for (const handler of handlers.get(name) || []) {
    try {
      handler(payload);
    } catch (e) {
      console.warn(`[live] Handler for ${name} failed:`, e);
    }
  }
}

function bind(name) {
  if (!socket || bound.has(name)) return;
  bound.add(name);
  socket.on(name, payload => dispatch(name, payload));
}

/** Called once by socket.js with the connected Socket.IO client. */
export function bindSocket(client) {
  socket = client;
  bound.clear();
  new Set([...SERVER_EVENTS, ...handlers.keys()]).forEach(bind);
}

export function onServerEvent(name, handler) {
  if (!handlers.has(name)) handlers.set(name, []);
  handlers.get(name).push(handler);
  bind(name);
}

/** Send to the server over the live connection. False if there is none. */
export function sendServer(name, payload) {
  if (!socket) return false;
  socket.emit(name, payload);
  return true;
}

/** True while the owner can see this screen. */
export function isVisible(screen) {
  const el = document.getElementById('screen-' + screen);
  const app = document.getElementById('app-screens');
  return !!el && !el.classList.contains('hidden') && !!app && !app.classList.contains('hidden');
}

/** refresh() runs on each listed event and every intervalMs, only while `screen`
 *  is visible. Calls never overlap: events during a refresh cause one more. */
export function subscribe(screen, events, refresh, intervalMs = 10000) {
  let running = false;
  let again = false;
  const run = async () => {
    if (!isVisible(screen)) return;
    if (running) { again = true; return; }
    running = true;
    try {
      do {
        again = false;
        await refresh();
      } while (again && isVisible(screen));
    } catch (e) {
      console.warn(`[live] Refresh of ${screen} failed:`, e);
    } finally {
      running = false;
    }
  };
  events.forEach(name => onServerEvent(name, run));
  if (intervalMs > 0) setInterval(run, intervalMs);
}

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.name = 'ApiError';
    this.status = status;   // 0 when the server could not be reached
    this.code = code;
  }
}

/** fetch + JSON. A plain-object body is sent as JSON. Throws ApiError built from
 *  the {error, code} body. auth.js adds the token to /api/ requests. */
export async function apiJson(url, opts = {}) {
  const options = { ...opts, headers: { ...(opts.headers || {}) } };
  const body = options.body;
  if (body !== undefined && body !== null && !(body instanceof FormData)) {
    if (typeof body !== 'string') options.body = JSON.stringify(body);
    options.headers['Content-Type'] = options.headers['Content-Type'] || 'application/json';
  }
  let res;
  try {
    res = await fetch(url, options);
  } catch (e) {
    throw new ApiError(0, 'request_failed', t('common.errors.request_failed'));
  }
  let data = null;
  try {
    data = await res.json();
  } catch (e) {
    console.debug('[live] No JSON body from', url, e);
  }
  if (!res.ok) {
    throw new ApiError(res.status, (data && data.code) || 'request_failed',
      (data && data.error) || t('common.errors.request_failed'));
  }
  return data;
}

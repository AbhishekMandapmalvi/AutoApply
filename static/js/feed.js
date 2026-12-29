/* ═══════════════════════════════════════════════════════════════
   LIVE FEED
   ═══════════════════════════════════════════════════════════════ */
import { escHtml } from './helpers.js';
import { t } from './i18n.js';

let feedStarted = false;
let feedHistoryLoaded = false;
// Row ids already shown: the socket and polling can deliver the same event.
const seenIds = new Set();
let clearedUpToId = 0;

// DB rows use other field names, and UTC timestamps without a zone.
function fromRow(row) {
  return {
    id: row.id,
    type: row.event_type,
    job_title: row.job_title,
    company: row.company,
    platform: row.platform,
    message: row.message,
    timestamp: row.created_at && row.created_at.replace(' ', 'T') + 'Z',
  };
}

async function fetchFeed(limit) {
  const res = await fetch(`/api/feed?limit=${limit}`);
  if (!res.ok) return null;
  // Newest-first from the API; reverse so the oldest is added first
  return (await res.json()).reverse();
}

/** Add events the dashboard missed, without repeating or restoring cleared ones. */
export async function syncFeed() {
  const rows = await fetchFeed(200);
  if (!rows) return;
  for (const row of rows) {
    if (row.id > clearedUpToId) addFeedItem(fromRow(row));
  }
}

export async function loadFeedHistory() {
  if (feedHistoryLoaded) return;
  try {
    const rows = await fetchFeed(50);
    if (!rows || !rows.length) return;
    clearedUpToId = 0;
    for (const row of rows) addFeedItem(fromRow(row));
    feedHistoryLoaded = true;
  } catch (e) {
    console.warn('[feed] Could not load history:', e);
  }
}

/** Show an event. Returns false if it was already shown. */
export function addFeedItem(evt) {
  if (evt.id != null) {
    if (seenIds.has(evt.id)) return false;
    seenIds.add(evt.id);
  }
  const list = document.getElementById('feed-list');
  // Remove empty placeholder on first item
  const empty = document.getElementById('feed-empty');
  if (empty) empty.remove();

  const item = document.createElement('div');
  item.className = 'feed-item';

  const time = evt.timestamp
    ? new Date(evt.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    : new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  const type = evt.type || 'INFO';

  // Backend sends job_title/company/platform/message
  const title = evt.job_title || evt.title || '';
  const company = evt.company || '';
  const platform = evt.platform || '';
  const message = evt.message || '';

  // Build the detail line: show job info if available, otherwise show message
  let detailHtml = '';
  if (title) {
    detailHtml = `<strong>${escHtml(title)}</strong>`;
    if (company) detailHtml += ` ${t('review.at')} <strong>${escHtml(company)}</strong>`;
    if (platform) detailHtml += ` <span class="text-dim">(${escHtml(platform)})</span>`;
    // Show message as a secondary line if it adds info beyond the title
    if (message && !message.includes(title)) {
      detailHtml += `<span class="feed-msg">${escHtml(message)}</span>`;
    }
  } else if (message) {
    detailHtml = `${escHtml(message)}`;
  }

  item.innerHTML = `
    <span class="feed-time">${time}</span>
    <span class="feed-badge ${escHtml(type)}">${escHtml(type)}</span>
    <span class="feed-detail">${detailHtml}</span>
  `;

  // Newest first: a late item goes below any with a higher id
  let before = list.firstChild;
  if (evt.id != null) {
    item.dataset.id = evt.id;
    for (const child of list.children) {
      if (Number(child.dataset.id) > evt.id) before = child.nextSibling;
    }
  }
  list.insertBefore(item, before);

  // Keep max 200 items
  while (list.children.length > 200) list.removeChild(list.lastChild);

  // Update counter
  updateFeedCount();
  return true;
}

export function clearFeed() {
  const list = document.getElementById('feed-list');
  list.innerHTML = `<div class="text-center text-dim" id="feed-empty" style="padding:40px 0;">${t('feed.empty')}</div>`;
  feedStarted = false;
  feedHistoryLoaded = false;
  clearedUpToId = Math.max(clearedUpToId, ...seenIds);
  seenIds.clear();
  updateFeedCount();
}

function updateFeedCount() {
  const list = document.getElementById('feed-list');
  const count = list.querySelectorAll('.feed-item').length;
  const el = document.getElementById('feed-count');
  if (el) el.textContent = count > 0 ? `(${count})` : '';
}

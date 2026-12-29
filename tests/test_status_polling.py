"""Dashboard polling fallback when the SocketIO connection is down (TASK-032 M0.5).

The dashboard tests run the real ES modules under Node against a small fake DOM
and fake fetch; they are skipped when Node is not installed. The rest cover the
server side: prompt recovery from the status endpoint, feed event ids, and the
rate limit budget.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from bot.state import BotState

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")

HARNESS = r"""
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const byId = new Map();
class El {
  constructor() {
    this.children = []; this.dataset = {}; this.attrs = {}; this.parentElement = null;
    this.textContent = ''; this.value = ''; this.classes = new Set();
    const c = this.classes;
    this.classList = {
      add: n => c.add(n), remove: n => c.delete(n), contains: n => c.has(n),
      toggle: (n, on) => ((on ?? !c.has(n)) ? c.add(n) : c.delete(n)),
    };
  }
  set className(v) { this.classes.clear(); v.split(' ').filter(Boolean).forEach(n => this.classes.add(n)); }
  get className() { return [...this.classes].join(' '); }
  set innerHTML(v) { this.html = v; this.children = []; }
  get innerHTML() { return this.html ?? this.textContent; }
  get firstChild() { return this.children[0] ?? null; }
  get lastChild() { return this.children.at(-1) ?? null; }
  get nextSibling() {
    const s = this.parentElement.children; return s[s.indexOf(this) + 1] ?? null;
  }
  insertBefore(el, ref) {
    el.parentElement = this;
    const i = ref ? this.children.indexOf(ref) : this.children.length;
    this.children.splice(i, 0, el);
    if (el.id) byId.set(el.id, el);
  }
  prepend(el) { this.insertBefore(el, this.firstChild); }
  removeChild(el) { this.children.splice(this.children.indexOf(el), 1); }
  remove() {}
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  querySelectorAll() { return this.children; }
  querySelector() { return null; }
  scrollIntoView() {}
}
const el = id => {
  if (!byId.has(id)) byId.set(id, new El());
  return byId.get(id);
};
el('review-card').classList.add('hidden');
el('modal-login-gate').classList.add('hidden');
el('login-gate-url').parentElement = new El();

globalThis.window = { location: { search: '' } };
globalThis.localStorage = { getItem: () => LOCALE, setItem: () => {} };
globalThis.document = {
  documentElement: {},
  getElementById: id =>
    (id === 'live-updates-indicator' || id === 'feed-empty') ? byId.get(id) ?? null : el(id),
  createElement: () => new El(),
  querySelectorAll: () => [],
};

const timers = new Map();
let nextTimer = 1;
globalThis.setInterval = (fn, ms) => { timers.set(nextTimer, { fn, ms }); return nextTimer++; };
globalThis.clearInterval = id => timers.delete(id);

const server = { status: {}, feed: [], calls: [] };
globalThis.fetch = async url => {
  server.calls.push(url);
  let body = {};
  if (url.startsWith('/static/locales/')) {
    body = JSON.parse(readFileSync(new URL('./' + url.split('/').pop(), import.meta.url)));
  } else if (url === '/api/bot/status') body = server.status;
  else if (url.startsWith('/api/feed')) body = [...server.feed];
  return { ok: true, status: 200, json: async () => body };
};

const flush = () => new Promise(r => setImmediate(r));
const settle = async () => { for (let i = 0; i < 20; i++) await flush(); };
const row = (id, type) => ({
  id, event_type: type, job_title: 'Role ' + id, company: 'Acme',
  platform: 'x', message: '', created_at: '2026-01-01 10:00:00',
});
const feedIds = () => el('feed-list').children.map(c => Number(c.dataset.id));

const { initSocket, POLL_INTERVAL_MS } = await import('./socket.js');
const feed = await import('./feed.js');
await settle();

// The uptime counter has its own timer; only look at the poll timer
const pollTimers = () => [...timers.values()].filter(x => x.ms === POLL_INTERVAL_MS);
// Fire it, as the browser would after one interval
async function tick() {
  const polls = pollTimers();
  assert.equal(polls.length, 1, 'exactly one poll timer');
  polls[0].fn();
  await settle();
}
const indicator = () => byId.get('live-updates-indicator');
const locale = JSON.parse(readFileSync(new URL('./' + LOCALE + '.json', import.meta.url)));
"""

SOCKET_MISSING = r"""
// The socket.io script was blocked: io is undefined
server.status = {
  status: 'running', jobs_found_today: 7, applied_today: 3, errors_today: 1,
  awaiting_review: true, awaiting_login: false,
  review_context: { job_title: 'Role', company: 'Acme', apply_url: 'u', cover_letter: 'draft' },
};
server.feed = [row(2, 'REVIEW'), row(1, 'FOUND')];
initSocket();
await settle();

assert.equal(indicator().textContent, locale.feed.live_disconnected);
assert.equal(indicator().classList.contains('hidden'), false);
assert.equal(el('stat-found').textContent, 7);
assert.equal(el('stat-applied').textContent, 3);
assert.equal(el('stat-errors').textContent, 1);
assert.equal(el('review-card').classList.contains('hidden'), false);
assert.equal(el('review-cover-letter').value, 'draft');
assert.deepEqual(feedIds(), [2, 1]);

// A later poll keeps the user's edits and adds only new rows
el('review-cover-letter').value = 'my edit';
server.feed = [row(3, 'FOUND'), ...server.feed];
await tick();
assert.equal(el('review-cover-letter').value, 'my edit');
assert.deepEqual(feedIds(), [3, 2, 1]);

// Cleared items do not come back
feed.clearFeed();
await tick();
assert.deepEqual(feedIds(), []);

// The review is answered and a login prompt appears
server.status = {
  status: 'running', awaiting_review: false, awaiting_login: true,
  login_context: { domain: 'jobs.example.com', portal_type: 'generic', url: 'https://jobs.example.com' },
};
await tick();
assert.equal(el('review-card').classList.contains('hidden'), true);
assert.equal(el('modal-login-gate').classList.contains('hidden'), false);
el('login-gate-password').value = 'typed';
await tick();
assert.equal(el('login-gate-password').value, 'typed');
"""

SOCKET_DROPS = r"""
const handlers = {};
globalThis.io = () => ({ on: (name, fn) => { handlers[name] = fn; } });
initSocket();
handlers.connect();
await settle();
assert.equal(pollTimers().length, 0, 'no polling while connected');
assert.equal(indicator(), undefined);
assert.ok(!server.calls.includes('/api/bot/status'));

handlers.disconnect();
handlers.connect_error();
assert.equal(indicator().classList.contains('hidden'), false);

// Socket first, poll second
server.status = { status: 'running', jobs_found_today: 1 };
handlers.feed_event({ id: 1, type: 'FOUND', job_title: 'Role 1', company: 'Acme' });
server.feed = [row(2, 'FOUND'), row(1, 'FOUND')];
await tick();
assert.deepEqual(feedIds(), [2, 1]);

// Poll first, socket second: not shown or counted twice
handlers.feed_event({ id: 2, type: 'FOUND', job_title: 'Role 2', company: 'Acme' });
assert.deepEqual(feedIds(), [2, 1]);
assert.equal(el('stat-found').textContent, 1);

// Reconnect: catch up on the feed, stop polling, hide the indicator
server.feed = [row(3, 'FOUND'), ...server.feed];
handlers.connect();
await settle();
assert.deepEqual(feedIds(), [3, 2, 1]);
assert.equal(pollTimers().length, 0);
assert.equal(indicator().classList.contains('hidden'), true);
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("scenario", [SOCKET_MISSING, SOCKET_DROPS], ids=["no-socket", "drops"])
@pytest.mark.parametrize("locale", ["en", "es"])
def test_dashboard_without_socket(tmp_path, locale, scenario):
    for source in [*ROOT.glob("static/js/*.js"), *ROOT.glob("static/locales/*.json")]:
        shutil.copy(source, tmp_path / source.name)
    (tmp_path / "package.json").write_text('{"type": "module"}', encoding="utf-8")
    script = f"const LOCALE = '{locale}';\n{HARNESS}\n{scenario}\nprocess.exit(0);\n"
    (tmp_path / "harness.mjs").write_text(script, encoding="utf-8")

    result = subprocess.run(
        [NODE, "harness.mjs"], cwd=tmp_path, capture_output=True,
        text=True, encoding="utf-8", timeout=60,
    )

    assert result.returncode == 0, result.stderr


def test_poll_interval_fits_rate_limits():
    """Polling leaves most of each bucket for the user's clicks."""
    from app import _RateLimiter

    source = (ROOT / "static/js/socket.js").read_text(encoding="utf-8")
    interval = int(re.search(r"POLL_INTERVAL_MS = (\d+)", source).group(1)) / 1000
    limiter = _RateLimiter()

    # Ten minutes of polling plus six bot clicks a minute
    requests = []
    for i in range(int(600 / interval)):
        requests += [(i * interval, "/api/bot/status", "GET"), (i * interval, "/api/feed", "GET")]
    requests += [(i * 10 + 7, "/api/bot/review/approve", "POST") for i in range(60)]

    for at, path, method in sorted(requests):
        with patch("app.time.monotonic", return_value=at):
            assert limiter.check("127.0.0.1", path, method) is None, (at, path)


def test_review_context_is_served_until_answered():
    state = BotState()
    state.start()
    state.begin_review({"job_title": "Role"})
    assert state.get_status_dict()["review_context"] == {"job_title": "Role"}

    state.set_review_decision("approve")
    assert state.get_status_dict()["review_context"] is None


def test_stop_clears_prompts_and_gates_stay_released():
    state = BotState()
    state.start()
    state.begin_review({"job_title": "Role"})
    state.begin_login_gate("example.com", "generic", "https://example.com")
    state.stop()
    state.begin_review({"job_title": "Late"})
    state.begin_login_gate("example.com", "generic", "https://example.com")

    status = state.get_status_dict()
    assert not status["awaiting_review"] and not status["awaiting_login"]
    assert status["review_context"] is None and status["login_context"] is None
    assert state.wait_for_review()[0] == "stop"
    assert state.wait_for_login() == "stop"


@pytest.mark.parametrize("mode", ["review", "full_auto"])
def test_bot_arms_prompts_before_emitting_and_sends_row_ids(mode):
    from bot.apply.base import ApplyResult
    from bot.bot import run_bot
    from tests.test_bot_loop import FakeRawJob, _make_config, _make_scored

    state = BotState()
    state.start()
    raw = FakeRawJob()

    def search(*args, **kwargs):
        yield raw
        state.stop()

    searcher = MagicMock()
    searcher.return_value.search.side_effect = search
    db = MagicMock()
    db.save_feed_event.side_effect = iter(range(1, 100))
    seen = {}

    def emit(_name, data):
        assert isinstance(data["id"], int)
        # A decision made as soon as the event arrives must not be discarded
        if data["type"] == "REVIEW":
            seen["REVIEW"] = state.get_status_dict()["review_context"]
            state.set_review_decision("skip")
        if data["type"] == "LOGIN_REQUIRED":
            seen["LOGIN_REQUIRED"] = state.get_status_dict()["login_context"]
            state.set_login_decision("skip")

    login = ApplyResult(success=False, login_required=True, login_domain="example.com")
    with patch("bot.bot.SEARCHERS", {"linkedin": searcher}), \
            patch("bot.bot.BrowserManager"), \
            patch("bot.bot.score_job", return_value=_make_scored(raw=raw)), \
            patch("bot.bot._save_job_description", return_value=None), \
            patch("bot.bot._generate_docs", return_value=("r", "c", "letter", None)), \
            patch("bot.bot._apply_to_job", return_value=login), \
            patch("bot.bot._save_application"), \
            patch("bot.bot.time.sleep"):
        run_bot(state, _make_config(apply_mode=mode), db, emit_func=emit)

    if mode == "review":
        assert seen["REVIEW"]["cover_letter"] == "letter"
        assert seen["REVIEW"]["apply_url"] == raw.apply_url
    else:
        assert seen["LOGIN_REQUIRED"]["url"] == raw.apply_url


def test_status_endpoint_and_locales():
    for name in ("en", "es"):
        data = json.loads((ROOT / f"static/locales/{name}.json").read_text(encoding="utf-8"))
        assert data["feed"]["live_disconnected"]
    assert "review_context" in BotState().get_status_dict()

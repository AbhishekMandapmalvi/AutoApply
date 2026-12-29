"""The dashboard says when live updates are down.

Runs the real ES modules under Node against a small fake DOM; skipped when Node
is not installed.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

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
globalThis.window = { location: { search: '' } };
globalThis.localStorage = { getItem: () => LOCALE, setItem: () => {} };
globalThis.document = {
  documentElement: {},
  getElementById: id =>
    id === 'live-updates-indicator' ? byId.get(id) ?? null : el(id),
  createElement: () => new El(),
  querySelectorAll: () => [],
};

const timers = new Map();
let nextTimer = 1;
globalThis.setInterval = (fn, ms) => { timers.set(nextTimer, { fn, ms }); return nextTimer++; };
globalThis.clearInterval = id => timers.delete(id);

globalThis.fetch = async url => {
  const body = JSON.parse(readFileSync(new URL('./' + url.split('/').pop(), import.meta.url)));
  return { ok: true, status: 200, json: async () => body };
};

const settle = async () => { for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r)); };
const { initSocket } = await import('./socket.js');
await settle();
const indicator = () => byId.get('live-updates-indicator');
const locale = JSON.parse(readFileSync(new URL('./' + LOCALE + '.json', import.meta.url)));
"""

SOCKET_MISSING = r"""
// The socket.io script was blocked: io is undefined
initSocket();
assert.equal(indicator().textContent, locale.feed.live_disconnected);
assert.equal(indicator().classList.contains('hidden'), false);
"""

SOCKET_DROPS = r"""
const handlers = {};
globalThis.io = () => ({ on: (name, fn) => { handlers[name] = fn; } });
initSocket();
handlers.connect();
assert.equal(indicator(), undefined);
handlers.disconnect();
assert.equal(indicator().classList.contains('hidden'), false);
handlers.connect();
assert.equal(indicator().classList.contains('hidden'), true);
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("scenario", [SOCKET_MISSING, SOCKET_DROPS], ids=["no-socket", "drops"])
@pytest.mark.parametrize("locale", ["en", "es"])
def test_live_update_indicator(tmp_path, locale, scenario):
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

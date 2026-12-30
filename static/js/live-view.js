/* LIVE VIEW of the application form on the Apply page (#252).
   The app's browser runs out of sight; the server sends pictures of it and this
   passes on the owner's mouse and keyboard. It never clicks or types by itself. */
import { t } from './i18n.js';
import { apiJson, isVisible, onServerEvent, sendServer } from './live.js';

const NAMED = new Set(['Enter', 'Tab', 'Backspace', 'Delete', 'Escape', 'Home', 'End',
  'PageUp', 'PageDown', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown']);
const WITH_CTRL = new Set(['a', 'c', 'x', 'z', 'y', 'ArrowLeft', 'ArrowRight', 'Home', 'End',
  'Backspace', 'Delete']);
const RENEW = 5000;
const FLUSH = 30;

let box, stage, picture, note, keys, enter, toggle, heading, extras;
let report = () => {};
let item = null;          // the application that is open in the app's browser
let page = null;          // {width, height} of the last picture
let inWindow = false;
let watching = false;
let queue = [];
let timer = null;
let url = null;

function el(tag, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  return node;
}

/** Items whose form is, or may be, on the page of the app's browser. */
export function isOpen(entry) {
  return ['preparing', 'ready', 'submitted'].includes(entry.state)
    || (entry.state === 'failed' && entry.reason_code === 'validation_error');
}

export function init({ showError }) {
  report = showError;
  box = el('section', 'live-view hidden');
  heading = el('h3', 'live-view-title');
  heading.id = 'live-view-title';
  box.setAttribute('aria-labelledby', heading.id);
  const help = el('p', 'live-view-help');
  help.dataset.i18n = 'ready-queue.live.help';
  help.textContent = t('ready-queue.live.help');
  toggle = el('button', 'btn btn-sm btn-ghost');
  toggle.type = 'button';
  toggle.id = 'live-view-window';
  toggle.addEventListener('click', switchWindow);
  // Tab passes the picture by: once inside, Tab belongs to the form.
  enter = el('button', 'btn btn-sm btn-ghost');
  enter.type = 'button';
  enter.id = 'live-view-enter';
  enter.dataset.i18n = 'ready-queue.live.enter';
  enter.textContent = t('ready-queue.live.enter');
  enter.addEventListener('click', () => keys.focus({ preventScroll: true }));
  const bar = el('div', 'live-view-bar');
  const buttons = el('div', 'live-view-buttons');
  buttons.append(enter, toggle);
  bar.append(help, buttons);
  extras = el('div', 'live-view-extras');
  extras.setAttribute('aria-live', 'polite');

  stage = el('div', 'live-view-stage');
  picture = el('img', 'live-view-picture');
  picture.alt = '';
  picture.addEventListener('load', () => URL.revokeObjectURL(picture.dataset.old || ''));
  note = el('p', 'live-view-note');
  note.setAttribute('role', 'status');
  // An empty text field over the picture receives keys, pasted text and input methods.
  keys = el('textarea', 'live-view-keys');
  keys.id = 'live-view-keys';
  keys.tabIndex = -1;
  keys.autocomplete = 'off';
  keys.spellcheck = false;
  stage.append(picture, keys, note);
  box.append(heading, bar, extras, stage);

  listen();
  onServerEvent('live_frame', onFrame);
  onServerEvent('connect', () => { watching = false; watch(); });
  onServerEvent('disconnect', () => {
    watching = false;
    if (item) say('ready-queue.live.lost');
  });
  setInterval(watch, RENEW);
  new ResizeObserver(() => { if (watching) watch(); }).observe(stage);
  return box;
}

/** Called with every refresh of the queue: the open application, or null. */
export function show(entry) {
  const changed = (entry && entry.id) !== (item && item.id);
  item = entry;
  box.classList.toggle('hidden', !item);
  if (changed) {
    clearPicture();
    inWindow = false;
  }
  if (!item) return leave();
  heading.textContent = t('ready-queue.live.title', { title: item.title, company: item.company });
  keys.setAttribute('aria-label', t('ready-queue.live.label'));
  box.dataset.state = item.state;
  describe();
  watch();
  if (changed) box.scrollIntoView({ block: 'start' });
}

function describe() {
  toggle.textContent = t(`ready-queue.live.${inWindow ? 'hide_window' : 'show_window'}`);
  toggle.disabled = item.state === 'preparing';
  keys.disabled = item.state === 'preparing' || inWindow;
  enter.disabled = keys.disabled || !page;
  if (inWindow) say('ready-queue.live.in_window');
  else if (item.state === 'preparing') say('ready-queue.live.filling');
  else say(page ? null : 'ready-queue.live.waiting');
}

function say(key) {
  const text = key ? t(key) : '';
  if (note.textContent !== text) note.textContent = text;
  note.classList.toggle('hidden', !text);
}

function clearPicture() {
  page = null;
  queue = [];
  if (url) URL.revokeObjectURL(url);
  url = null;
  picture.removeAttribute('src');
  stage.classList.remove('live-view-fitted');
  stage.style.aspectRatio = '';
  extras.replaceChildren();
}

function watch() {
  if (!item || !isVisible('queue') || document.hidden) return leave();
  // The size asked for must not depend on the size received: that could go in circles.
  watching = sendServer('live_watch', {
    w: Math.round(stage.clientWidth),
    h: Math.round(Math.max(420, Math.min(1100, window.innerHeight * 0.78))) });
}

function leave() {
  if (watching) sendServer('live_leave');
  watching = false;
}

function onFrame(frame) {
  sendServer('live_seen', frame.seq);
  if (!item) return;
  const fresh = URL.createObjectURL(new Blob([frame.image], { type: 'image/jpeg' }));
  picture.dataset.old = url || '';
  picture.src = url = fresh;
  page = { width: frame.width, height: frame.height };
  stage.style.aspectRatio = `${page.width} / ${page.height}`;
  stage.classList.add('live-view-fitted');
  inWindow = frame.window;
  describe();
  showExtras(frame);
}

function showExtras(frame) {
  const signature = JSON.stringify([frame.links, frame.file_asked]);
  if (extras.dataset.signature === signature) return;
  extras.dataset.signature = signature;
  const rows = (frame.links || []).filter(link => /^https?:\/\//i.test(link)).map(link => {
    const row = el('p');
    const anchor = el('a');
    anchor.href = link;
    anchor.target = '_blank';
    anchor.rel = 'noopener noreferrer';
    anchor.textContent = t('ready-queue.live.link', { url: link });
    row.append(anchor);
    return row;
  });
  if (frame.file_asked) {
    const row = el('p');
    row.textContent = t('ready-queue.live.file');
    rows.push(row);
  }
  extras.replaceChildren(...rows);
}

async function switchWindow() {
  toggle.disabled = true;
  try {
    const { shown } = await apiJson('/api/queue/window', { method: 'POST', body: { shown: !inWindow } });
    inWindow = shown;
  } catch (e) {
    report(e.message);
  }
  toggle.disabled = false;
  if (item) describe();
}

/* -- the owner's input ----------------------------------------------------- */

function send(event) {
  if (!item || item.state === 'preparing' || inWindow || !page) return;
  const last = queue[queue.length - 1];
  if (event.t === 'move' && last && last.t === 'move') queue.pop();
  if (event.t === 'wheel' && last && last.t === 'wheel') {
    last.dx += event.dx;
    last.dy += event.dy;
  } else {
    queue.push(event);
  }
  if (event.t === 'move' || event.t === 'wheel') {
    if (!timer) timer = setTimeout(flush, FLUSH);
  } else {
    flush();
  }
}

function flush() {
  clearTimeout(timer);
  timer = null;
  while (queue.length) sendServer('live_input', queue.splice(0, 100));
}

function at(event) {
  const area = keys.getBoundingClientRect();
  const x = (event.clientX - area.left) * page.width / area.width;
  const y = (event.clientY - area.top) * page.height / area.height;
  return { x: Math.max(0, Math.min(page.width - 1, x)), y: Math.max(0, Math.min(page.height - 1, y)) };
}

function listen() {
  keys.addEventListener('pointerdown', e => {
    if (e.button !== 0 || !page) return;
    keys.focus({ preventScroll: true });
    if (e.pointerType === 'mouse') keys.setPointerCapture(e.pointerId);
  });
  keys.addEventListener('mousedown', e => {
    if (e.button !== 0 || !page) return;
    e.preventDefault();
    keys.focus({ preventScroll: true });
    send({ t: 'down', ...at(e), n: Math.max(1, Math.min(3, e.detail)) });
  });
  keys.addEventListener('mouseup', e => {
    if (e.button === 0 && page) send({ t: 'up', ...at(e) });
  });
  keys.addEventListener('mousemove', e => { if (page) send({ t: 'move', ...at(e) }); });
  keys.addEventListener('wheel', e => {
    if (!page || e.ctrlKey) return;             // Ctrl + wheel zooms the whole page
    e.preventDefault();
    const step = e.deltaMode === 1 ? 32 : 1;
    send({ t: 'wheel', ...at(e), dx: e.deltaX * step, dy: e.deltaY * step });
  }, { passive: false });
  keys.addEventListener('keydown', e => {
    if (e.key === 'F6') {                       // the way out for keyboard users
      e.preventDefault();
      enter.focus();
      return;
    }
    if (e.isComposing || e.metaKey || e.key === 'Process' || e.key === 'Dead') return;
    const typed = e.key.length === 1;
    if (e.ctrlKey && !e.getModifierState('AltGraph')) {
      const key = typed ? e.key.toLowerCase() : e.key;
      if (!WITH_CTRL.has(key)) return;          // Ctrl+V arrives as "paste"
      e.preventDefault();
      send({ t: 'key', key, ctrl: true, shift: e.shiftKey });
    } else if (typed || NAMED.has(e.key)) {
      e.preventDefault();
      send({ t: 'key', key: e.key, shift: e.shiftKey });
    }
  });
  keys.addEventListener('paste', e => {
    e.preventDefault();
    const text = e.clipboardData.getData('text/plain').slice(0, 10000);
    if (text) send({ t: 'text', text });
  });
  // Text from an input method or a touch keyboard.
  keys.addEventListener('input', e => {
    if (e.isComposing) return;
    if (keys.value) send({ t: 'text', text: keys.value.slice(0, 10000) });
    keys.value = '';
  });
  keys.addEventListener('compositionend', () => {
    if (keys.value) send({ t: 'text', text: keys.value.slice(0, 10000) });
    keys.value = '';
  });
}

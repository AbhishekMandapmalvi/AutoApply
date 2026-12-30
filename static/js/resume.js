/* RESUME - #resume-root (#239). The one file attached to every application,
   shown exactly as employers receive it. */
import { t, getLocale } from './i18n.js';
import { apiJson } from './live.js';
import { fileAction, pdfUrl } from './files.js';

let root = null;
let preview = '';      // blob URL of the shown PDF
let shown = '';        // which file the preview shows
let latest = 0;        // drops answers that arrive out of order
const ui = {};

function el(tag, className, key, parent) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (key) {
    node.dataset.i18n = key;
    node.textContent = t(key);
  }
  if (parent) parent.append(node);
  return node;
}

function button(className, key, parent, action) {
  const node = el('button', `btn ${className}`, key, parent);
  node.type = 'button';
  node.addEventListener('click', action);
  return node;
}

export function init() {
  root = document.getElementById('resume-root');
  if (!root) return;
  const card = el('div', 'card resume-card', '', root);
  ui.empty = el('p', 'resume-empty hidden', 'resume.empty', card);
  ui.file = el('div', 'resume-file hidden', '', card);
  el('p', 'resume-label', 'resume.employers_see', ui.file);
  ui.name = el('p', 'resume-name', '', ui.file);
  ui.added = el('p', 'resume-added', '', ui.file);

  ui.input = el('input', 'hidden', '', card);
  ui.input.type = 'file';
  ui.input.id = 'resume-file-input';
  ui.input.accept = '.pdf,.docx';
  ui.input.addEventListener('change', upload);
  const actions = el('div', 'resume-actions', '', card);
  ui.upload = button('btn-primary', 'resume.upload', actions, () => ui.input.click());
  ui.upload.id = 'resume-upload';
  ui.show = button('btn-secondary', 'resume.show_in_folder', actions,
    () => fileAction(ui.show, () => apiJson('/api/answer-sheet/resume/show', { method: 'POST' })));
  ui.remove = button('btn-ghost', 'resume.remove', actions, remove);
  ui.remove.id = 'resume-remove';
  el('p', 'resume-hint', 'resume.limits', card);
  ui.error = el('p', 'resume-error text-danger', '', card);
  ui.error.setAttribute('role', 'alert');

  ui.preview = el('div', 'resume-preview', '', root);
}

export async function load() {
  if (!root) return;
  const mine = ++latest;
  try {
    const data = await apiJson('/api/resume');
    if (mine === latest) render(data);
  } catch (e) {
    if (mine === latest) ui.error.textContent = e.message;
  }
}

function announce(key) {
  document.getElementById('screen-resume-status').textContent = t(key);
}

function setBusy(busy) {
  ui.upload.disabled = busy;
  ui.remove.disabled = busy;
}

async function change(options, done) {
  latest += 1;           // an earlier load must not overwrite the result
  ui.error.textContent = '';
  setBusy(true);
  try {
    render(await apiJson('/api/resume', options));
    announce(done);
  } catch (e) {
    ui.error.textContent = e.message;    // the current resume stays
  } finally {
    setBusy(false);
  }
}

async function upload() {
  const [file] = ui.input.files;
  if (!file) return;
  const body = new FormData();
  body.append('file', file);
  await change({ method: 'POST', body }, 'resume.uploaded');
  ui.input.value = '';   // the same file can be chosen again
}

async function remove() {
  if (!window.confirm(t('resume.confirm_remove'))) return;
  await change({ method: 'DELETE' }, 'resume.removed');
  ui.upload.focus();
}

function render({ resume, problem }) {
  ui.error.textContent = problem ? t(`common.errors.${problem}`) : '';
  ui.empty.classList.toggle('hidden', !!resume);
  ui.file.classList.toggle('hidden', !resume);
  ui.show.classList.toggle('hidden', !resume);
  ui.remove.classList.toggle('hidden', !resume && !problem);
  ui.upload.dataset.i18n = resume ? 'resume.replace' : 'resume.upload';
  ui.upload.textContent = t(ui.upload.dataset.i18n);
  if (resume) {
    ui.name.textContent = resume.name;
    ui.added.textContent = t('resume.added', {
      date: new Date(resume.added_at).toLocaleDateString(getLocale(), { dateStyle: 'long' }),
      size: Math.max(1, Math.round(resume.size / 1024)),
    });
  }
  showPreview(resume);
}

async function showPreview(resume) {
  const file = resume ? `${resume.name} ${resume.added_at} ${resume.size}` : '';
  if (file === shown) return;
  shown = file;
  ui.preview.replaceChildren();
  if (preview) URL.revokeObjectURL(preview);
  preview = '';
  if (!resume) return;
  if (!resume.can_preview) {
    el('p', 'text-muted', 'resume.no_preview', ui.preview);
    return;
  }
  try {
    const url = await pdfUrl('/api/resume/file');
    if (file !== shown) {
      URL.revokeObjectURL(url);
      return;
    }
    preview = url;
    const frame = el('iframe', 'resume-preview-frame', '', ui.preview);
    frame.title = t('resume.preview_title');
    frame.src = url;
  } catch (e) {
    console.warn('[resume] No preview:', e);
    if (file !== shown) return;
    shown = '';          // tried again when the screen is opened next
    el('p', 'text-danger', 'resume.preview_failed', ui.preview);
  }
}

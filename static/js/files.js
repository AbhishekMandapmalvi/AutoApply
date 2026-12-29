/* ═══════════════════════════════════════════════════════════════
   FILES — open and download files that need the API token
   ═══════════════════════════════════════════════════════════════ */
// A link, an <iframe src> or window.open() on an /api/ address sends no token.
// These helpers fetch the file first (auth.js adds the token).
import { t } from './i18n.js';

// A saved page comes from outside. A blob URL would carry the app's origin, so
// HTML is only ever shown in a frame with no rights at all, and may load nothing.
const PAGE_POLICY = '<meta http-equiv="Content-Security-Policy" '
  + 'content="default-src \'none\'; style-src \'unsafe-inline\'">';

async function request(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res;
}

function serverFileName(res) {
  const header = res.headers.get('content-disposition') || '';
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (encoded) return decodeURIComponent(encoded[1]);
  const plain = /filename="?([^";]+)"?/i.exec(header);
  return plain ? plain[1] : '';
}

/** A blob URL for a PDF. The type is forced, so it is never read as a page.
 *  The caller revokes the URL. */
export async function pdfUrl(url) {
  const blob = await (await request(url)).blob();
  return URL.createObjectURL(new Blob([blob], { type: 'application/pdf' }));
}

/** Save the file under the name the server gives it. */
export async function downloadFile(url, fallbackName) {
  const res = await request(url);
  const href = URL.createObjectURL(await res.blob());
  const link = document.createElement('a');
  link.href = href;
  link.download = serverFileName(res) || fallbackName;
  document.body.append(link);
  link.click();
  link.remove();
  // The desktop window asks where to save first, so do not revoke at once.
  setTimeout(() => URL.revokeObjectURL(href), 60_000);
}

/** A frame showing a saved HTML page without scripts or access to the app. */
export async function pageFrame(url, title) {
  const html = await (await request(url)).text();
  const frame = document.createElement('iframe');
  frame.setAttribute('sandbox', '');
  frame.title = title;
  frame.className = 'saved-page-frame';
  frame.srcdoc = PAGE_POLICY + html;
  return frame;
}

/** Run a file action; if it fails, say so right after `control`. */
export async function fileAction(control, action) {
  if (control.nextElementSibling?.classList.contains('file-error')) {
    control.nextElementSibling.remove();
  }
  try {
    await action();
  } catch (e) {
    console.warn('[files] Could not get the file:', e);
    const message = document.createElement('span');
    message.className = 'file-error text-danger';
    message.setAttribute('role', 'alert');
    message.textContent = t('common.errors.request_failed');
    control.after(message);
  }
}

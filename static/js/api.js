const token = document.querySelector('meta[name="autoapply-token"]')?.content ?? '';
const htmlEntities = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

export function escHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (character) => htmlEntities[character]);
}

export async function apiFetch(path, options = {}) {
  const url = new URL(path, window.location.origin);
  if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/')) {
    throw new Error('Endereço de API local inválido.');
  }

  const headers = new Headers(options.headers);
  headers.set('Authorization', `Bearer ${token}`);
  const response = await fetch(url, { ...options, headers, redirect: 'error' });

  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const error = new Error(
      typeof body.error === 'string'
        ? body.error
        : body.error?.message || `Falha na operação (HTTP ${response.status}).`,
    );
    error.diagnostic = body.error;
    throw error;
  }

  const type = response.headers.get('content-type');
  return type?.includes('application/json') ? response.json() : response;
}

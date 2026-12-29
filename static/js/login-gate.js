/* ═══════════════════════════════════════════════════════════════
   LOGIN GATE MODAL — browser handoff for portal authentication
   Implements: FR-089 (browser handoff login gate)
   ═══════════════════════════════════════════════════════════════ */
import { t } from './i18n.js';

export function showLoginGateModal(ctx) {
  const modal = document.getElementById('modal-login-gate');
  document.getElementById('login-gate-domain').textContent = ctx.domain || t('login_gate.unknown');
  document.getElementById('login-gate-type').textContent = ctx.portal_type || 'generic';
  if (ctx.url) {
    const link = document.getElementById('login-gate-url');
    link.href = ctx.url;
    link.textContent = ctx.url;
    link.parentElement.classList.remove('hidden');
  }
  modal.classList.remove('hidden');
}

export function hideLoginGateModal() {
  const modal = document.getElementById('modal-login-gate');
  if (modal) modal.classList.add('hidden');
}

export async function loginGateDone() {
  try {
    await fetch('/api/portal-auth/login-decision', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ decision: 'done' }),
    });
    hideLoginGateModal();
  } catch (e) {
    console.warn('Login gate done error:', e);
  }
}

export async function loginGateSkip() {
  try {
    await fetch('/api/portal-auth/login-decision', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ decision: 'skip' }),
    });
    hideLoginGateModal();
  } catch (e) {
    console.warn('Login gate skip error:', e);
  }
}

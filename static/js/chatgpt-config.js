import { apiFetch } from './api.js';

const prefix = '/api/chatgpt';
const welcomeKey = 'autoapply-chatgpt-welcome-shown';

export function bindChatGPT({beforeChange, onSessionChange}) {
  const $ = id => document.getElementById(id);
  const provider = $('ai-provider');
  const model = $('ai-model');
  const modelPicker = $('chatgpt-model');
  const accounts = $('chatgpt-account');
  const signIn = $('chatgpt-sign-in');
  const retryVault = $('chatgpt-retry-vault');
  const cancelSignIn = $('chatgpt-cancel-sign-in');
  const signOut = $('chatgpt-sign-out');
  const reloadModels = $('chatgpt-reload-models');
  const test = $('assistant-ai-test');
  const statusText = $('chatgpt-status');
  const modelStatus = $('chatgpt-model-status');
  let state, timer, updating = false, welcomed = false;
  let catalogAccount;
  let version = 0;

  const selected = () => provider.value === 'chatgpt';

  function updateVisibility() {
    const enabled = selected();
    const usesApi = Boolean(provider.value) && !enabled;
    const pending = state?.status === 'pending';
    const connected = Boolean(state?.available);
    $('assistant-chatgpt').hidden = !enabled;
    $('ai-connection-check').hidden = !provider.value;
    $('assistant-key-status').hidden = !usesApi;
    $('assistant-remove-key').hidden = !usesApi;
    model.closest('label').hidden = !usesApi;
    $('ai-api_key').closest('label').hidden = !usesApi;
    $('ai-advanced').hidden = !usesApi;
    $('chatgpt-options').hidden = !connected && !state?.accounts?.length;
    $('chatgpt-account-field').hidden = !state?.accounts?.length;
    $('chatgpt-model-field').hidden = !connected;
    reloadModels.hidden = !connected;
    signOut.hidden = !state?.account_id;
    signIn.disabled = updating || pending || state?.status === 'vault_unavailable';
    retryVault.hidden = state?.status !== 'vault_unavailable';
    cancelSignIn.hidden = !pending;
    cancelSignIn.disabled = updating;
    signOut.disabled = updating || pending;
    reloadModels.disabled = updating || pending;
    accounts.disabled = updating || pending;
    modelPicker.disabled = updating || pending;
    test.disabled = enabled && (updating || pending || !connected || !modelPicker.value);
  }

  function renderStatus(next) {
    const lastChoice = accounts.value;
    state = next;
    accounts.replaceChildren(...(next.accounts || []).map(({id, label}) =>
      new Option(next.available && id === next.account_id ? `${label} (ativa)` : label, id)),
      new Option('Adicionar outra conta', ''));
    accounts.value = (lastChoice && Array.from(accounts.options).some(option => option.value === lastChoice))
      ? lastChoice : next.account_id || accounts.options[0]?.value || '';
    signIn.querySelector('span').textContent = next.available && accounts.value === next.account_id
      ? 'Reconectar com ChatGPT' : 'Entrar com ChatGPT';
    statusText.textContent = next.message || '';
    updateVisibility();
  }

  function showWelcome() {
    if (!selected() || !state?.available || welcomed || $('panel-settings').hidden) return;
    try { welcomed = localStorage.getItem(welcomeKey) === 'true'; } catch {}
    if (welcomed) return;
    $('chatgpt-welcome').showModal();
    welcomed = true;
    try { localStorage.setItem(welcomeKey, 'true'); } catch {}
  }

  function selectModel(value) {
    if (model.value === value) return;
    model.value = value;
    model.dispatchEvent(new Event('input', {bubbles: true}));
    model.dispatchEvent(new Event('change', {bubbles: true}));
  }

  async function loadModels(revision) {
    modelPicker.replaceChildren();
    modelStatus.hidden = false;
    modelStatus.textContent = 'Carregando modelos disponíveis na conta…';
    updateVisibility();
    try {
      const {models} = await apiFetch(prefix + '/models');
      if (revision !== version || !selected()) return;
      modelPicker.replaceChildren(...models.map(({id, label}) => new Option(label, id)));
      if (models.some(({id}) => id === model.value)) modelPicker.value = model.value;
      selectModel(modelPicker.value);
      catalogAccount = state.account_id;
      modelStatus.hidden = models.length > 0;
      modelStatus.textContent = 'A conta não retornou modelos disponíveis.';
    } catch (error) {
      if (revision !== version || !selected()) return;
      modelStatus.textContent = error.message;
      catalogAccount = undefined;
    }
    updateVisibility();
  }

  async function refresh({forceModels = false, sessionChanged = false} = {}) {
    const revision = ++version;
    clearTimeout(timer);
    try {
      const next = await apiFetch(prefix + '/status');
      if (revision !== version) return;
      if (catalogAccount !== next.account_id || !next.available) {
        modelPicker.replaceChildren();
        modelStatus.hidden = true;
        catalogAccount = undefined;
      }
      renderStatus(next);
      if (next.status === 'pending' && selected()) {
        timer = setTimeout(() => refresh({sessionChanged: true}), 1500);
        return;
      }
      if (selected() && next.available && (forceModels || catalogAccount !== next.account_id)) {
        await loadModels(revision);
      }
      if (revision !== version) return;
      if (sessionChanged) await onSessionChange();
      showWelcome();
    } catch (error) {
      if (revision !== version) return;
      statusText.textContent = error.message;
      if (state?.status === 'pending') {
        state = undefined;
        updateVisibility();
      }
    }
  }

  async function changeSession(endpoint, data) {
    const cancelling = endpoint === '/cancel-sign-in';
    if (updating || (state?.status === 'pending' && !cancelling)) return;
    updating = true;
    updateVisibility();
    try {
      await beforeChange();
      const result = await apiFetch(prefix + endpoint, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(data),
      });
      renderStatus(result);
      await refresh({forceModels: true, sessionChanged: true});
      if ((cancelling || endpoint === '/sign-out') && result.message) statusText.textContent = result.message;
    } catch (error) {
      statusText.textContent = error.message;
    } finally {
      updating = false;
      updateVisibility();
    }
  }

  provider.addEventListener('change', () => {
    updateVisibility();
    if (selected()) refresh();
  });
  accounts.addEventListener('change', () => {
    signIn.querySelector('span').textContent = state?.available && accounts.value === state.account_id
      ? 'Reconectar com ChatGPT' : 'Entrar com ChatGPT';
  });
  modelPicker.addEventListener('change', () => selectModel(modelPicker.value));
  signIn.onclick = () => changeSession('/sign-in', accounts.value ? {account_id: accounts.value} : {});
  retryVault.onclick = () => refresh();
  cancelSignIn.onclick = () => changeSession('/cancel-sign-in', {});
  signOut.onclick = () => changeSession('/sign-out', {});
  reloadModels.onclick = () => refresh({forceModels: true});
  updateVisibility();
  return {open() { if (selected()) return refresh(); }};
}

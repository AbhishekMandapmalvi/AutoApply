import { apiFetch } from './api.js';

const api = '/api/assistant/interview';
const get = id => document.getElementById(id);

export async function bindInterview({beforeStart, onImport, onReview, onApprove, aiAvailable}) {
  let state;
  let busy = false;
  let prepared = false;
  const output = get('interview-status');
  const answer = get('interview-answer');
  const history = get('interview-history');
  const form = get('interview-form');
  const consent = get('interview-use-ai');
  const question = get('interview-question');
  const view = id => get(`interview-${id}`);
  const buttons = [...get('assistant-interview').querySelectorAll('button')];

  function render() {
    const status = state?.status;
    const active = status === 'active';
    const reviewed = status === 'approved';
    view('start').hidden = Boolean(state);
    view('current').hidden = !active;
    view('resume').hidden = !state?.question || active;
    view('review').hidden = !state;
    view('review').textContent = reviewed ? 'Rever resumo' : 'Revisar resumo';
    view('approve').hidden = status !== 'review' || !prepared;
    question.textContent = state?.question ?? '';
    view('ai-option').hidden = !state?.professional_question || !aiAvailable();
    view('ai-notice').hidden = !state?.professional_question || !aiAvailable();
    history.replaceChildren();
    const exchanges = state?.exchanges ?? [];
    for (const exchange of exchanges) {
      const item = document.createElement('li');
      const prompt = document.createElement('strong');
      const reply = document.createElement('p');
      prompt.textContent = exchange.question;
      reply.textContent = exchange.answer ?? 'Pergunta pulada.';
      item.append(prompt, reply);
      history.append(item);
    }
    history.hidden = !exchanges.length;
    if (exchanges.length) history.scrollTop = history.scrollHeight;
    if (reviewed) output.textContent = 'Perfil aprovado para a busca.';
    else if (status === 'paused') output.textContent = 'Entrevista pausada. Você pode retomar daqui.';
    else if (status === 'review') output.textContent = prepared
      ? 'Revise os dados no perfil e aprove para liberar a busca.'
      : 'Seu resumo está pronto para revisão.';
    else output.textContent = '';
  }

  async function update(action, extra = {}) {
    const response = await apiFetch(api, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action, revision: state?.revision, ...extra }),
    });
    state = response.interview;
    render();
  }

  async function perform(operation) {
    if (busy) return;
    busy = true;
    buttons.forEach(button => { button.disabled = true; });
    output.textContent = 'Aguarde…';
    try {
      await operation();
    } catch (error) {
      output.textContent = error.message;
    } finally {
      busy = false;
      buttons.forEach(button => { button.disabled = false; });
    }
  }

  view('start').onclick = () => perform(async () => {
    await beforeStart();
    await update('start');
    answer.focus();
  });
  view('import').onclick = onImport;
  form.onsubmit = event => {
    event.preventDefault();
    return perform(async () => {
      const useAi = state.professional_question && aiAvailable() && consent.checked;
      await update('answer', { answer: answer.value, use_ai: Boolean(useAi) });
      answer.value = '';
      consent.checked = false;
      if (state.status === 'active') question.focus();
    });
  };
  view('skip').onclick = () => perform(async () => {
    await update('skip');
    answer.value = '';
    consent.checked = false;
    if (state.status === 'active') question.focus();
  });
  view('pause').onclick = () => perform(() => update('pause'));
  view('resume').onclick = () => perform(async () => {
    prepared = false;
    await update('resume');
    answer.focus();
  });
  view('review').onclick = () => perform(async () => {
    if (state.status === 'active' || state.status === 'paused') await update('finish');
    onReview(state, () => {
      prepared = true;
      render();
    });
  });
  view('approve').onclick = () => perform(async () => {
    await onApprove();
    await update('approve');
    prepared = false;
  });

  state = (await apiFetch(api)).interview;
  render();
  return render;
}

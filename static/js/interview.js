import { apiFetch } from './api.js';

const api = '/api/assistant/interview';
const get = id => document.getElementById(id);

export async function bindInterview({beforeStart, onImport, onReview, onApprove, aiAvailable}) {
  let state;
  let busy = false;
  let prepared = false;
  let choiceTopic;
  const output = get('interview-status');
  const answer = get('interview-answer');
  const history = get('interview-history');
  const form = get('interview-form');
  const consent = get('interview-use-ai');
  const question = get('interview-question');
  const view = id => get(`interview-${id}`);
  const buttons = [...get('assistant-interview').querySelectorAll('button')];

  function renderPrompt() {
    question.textContent = state?.question ?? '';
    view('hint').textContent = state?.hint ?? '';
    view('hint').hidden = !state?.hint;
    view('example').hidden = !state?.example;
    view('example-text').textContent = state?.example ?? '';

    const choices = state?.choices ?? [];
    view('choices').hidden = !choices.length;
    view('text-answer').hidden = Boolean(choices.length);
    const aiOption = Boolean(state?.ai_allowed && aiAvailable());
    view('ai-option').hidden = !aiOption;
    view('ai-notice').hidden = !aiOption;
    if (choiceTopic === state?.topic) return;
    choiceTopic = state?.topic;
    const list = view('choice-list');
    list.replaceChildren();
    for (const choice of choices) {
      const label = document.createElement('label');
      label.className = 'assistant-chip';
      const input = document.createElement('input');
      input.type = state.multiple_choices ? 'checkbox' : 'radio';
      input.name = 'interview-choice';
      input.value = choice;
      label.append(input, choice);
      list.append(label);
    }
  }

  function pendingAnswer() {
    return state.choices.length
      ? [...view('choice-list').querySelectorAll('input:checked')].map(input => input.value).join(', ')
      : answer.value;
  }

  function restoreDraft() {
    answer.value = state?.draft || '';
    consent.checked = false;
    const selections = new Set(answer.value.split(', '));
    view('choice-list').querySelectorAll('input').forEach(input => {
      input.checked = selections.has(input.value);
    });
  }

  function focusResponse() {
    if (state?.choices?.length) view('choice-list').querySelector('input')?.focus();
    else answer.focus();
  }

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
    renderPrompt();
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
    else if (status === 'paused') output.textContent = state.draft.trim()
      ? 'Entrevista pausada. Sua resposta em rascunho foi salva.'
      : 'Entrevista pausada. Você pode retomar daqui.';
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
    focusResponse();
  });
  view('import').onclick = onImport;
  form.onsubmit = event => {
    event.preventDefault();
    return perform(async () => {
      if (state?.status !== 'active') return;
      const useAi = state.ai_allowed && aiAvailable() && consent.checked;
      const reply = pendingAnswer();
      if (!reply.trim()) {
        throw new Error(state.choices.length ? 'Marque uma opção ou pule a pergunta.' : 'Escreva uma resposta ou pule a pergunta.');
      }
      await update('answer', { answer: reply, use_ai: Boolean(useAi) });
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
  view('pause').onclick = () => perform(() => update('pause', { draft: pendingAnswer() }));
  view('resume').onclick = () => perform(async () => {
    prepared = false;
    await update('resume');
    restoreDraft();
    focusResponse();
  });
  view('review').onclick = () => perform(async () => {
    if (state.status === 'active') await update('finish', { draft: pendingAnswer() });
    else if (state.status === 'paused') await update('finish');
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
  restoreDraft();
  return render;
}

import { apiFetch } from './api.js';
import { bindInterviewDictation } from './interview-stt.js';

const api = '/api/assistant/interview';
const get = id => document.getElementById(id);

export async function bindInterview({beforeStart, onImport, onReview, onApprove, aiAvailable, aiAllowed = () => false}) {
  let state;
  let busy = false;
  let choiceTopic;
  let historyIndex = null;
  let revisionDraft;
  const output = get('interview-status');
  const answer = get('interview-answer');
  const form = get('interview-form');
  const question = get('interview-question');
  const view = id => get(`interview-${id}`);
  const dictation = bindInterviewDictation({
    answer, button: view('dictate'), status: view('dictation-status'),
  });
  const buttons = [...get('assistant-interview').querySelectorAll('button')];

  function revising() {
    return historyIndex !== null && historyIndex === state.exchanges.length - 1
      && Boolean(state.revisable_prompt);
  }

  function displayedPrompt() {
    if (historyIndex === null) return state;
    return revising() ? state.revisable_prompt : state.exchanges[historyIndex];
  }

  function renderPrompt() {
    const prompt = displayedPrompt();
    const readOnly = historyIndex !== null && !revising();
    question.textContent = prompt?.question ?? '';
    answer.inputMode = prompt?.topic === 'contact_email' ? 'email' : 'text';
    view('hint').textContent = prompt?.hint ?? '';
    view('hint').hidden = !prompt?.hint;
    view('example').hidden = !prompt?.example;
    view('example-text').textContent = prompt?.example ?? '';
    view('history-answer').hidden = !readOnly;
    view('history-answer').textContent = readOnly ? prompt.answer ?? 'Pergunta pulada.' : '';
    form.hidden = readOnly;
    const editingPrevious = revising();
    view('submit').textContent = editingPrevious ? 'Salvar correção' : 'Responder';
    view('skip').textContent = editingPrevious ? 'Remover resposta' : 'Pular pergunta';
    view('skip').hidden = editingPrevious && !state.exchanges[historyIndex].answer;


    const choices = prompt?.choices ?? [];
    view('choices').hidden = !choices.length;
    view('text-answer').hidden = Boolean(choices.length);
    view('dictation').hidden = ['contact_name', 'contact_email'].includes(prompt?.topic);
    const canUseAI = prompt?.ai_allowed && aiAvailable() && aiAllowed();
    view('ai-settings').hidden = !prompt?.ai_allowed || canUseAI;
    view('ai-notice').hidden = !canUseAI;
    const choiceKey = choices.length ? prompt.topic : null;
    if (choiceTopic === choiceKey) return;
    choiceTopic = choiceKey;
    const list = view('choice-list');
    list.replaceChildren();
    for (const choice of choices) {
      const label = document.createElement('label');
      label.className = 'assistant-chip';
      const input = document.createElement('input');
      input.type = prompt.multiple_choices ? 'checkbox' : 'radio';
      input.name = 'interview-choice';
      input.value = choice;
      label.append(input, choice);
      list.append(label);
    }
  }

  function pendingAnswer() {
    return displayedPrompt()?.choices?.length
      ? [...view('choice-list').querySelectorAll('input:checked')].map(input => input.value).join(', ')
      : answer.value;
  }

  function restoreDraft() {
    answer.value = revising()
      ? revisionDraft ?? state.exchanges[historyIndex].answer ?? ''
      : state?.draft ?? '';
    const selections = new Set(answer.value.split(', '));
    view('choice-list').querySelectorAll('input').forEach(input => {
      input.checked = selections.has(input.value);
    });
  }

  function focusResponse() {
    if (displayedPrompt()?.choices?.length) view('choice-list').querySelector('input')?.focus();
    else answer.focus();
  }

  function renderNavigation() {
    const navigation = view('navigation');
    navigation.hidden = !state?.exchanges.length;
    const container = view('current').hidden ? view('log') : view('current');
    if (navigation.parentElement !== container) container.prepend(navigation);
    view('previous').disabled = busy || historyIndex === 0;
    view('next').hidden = historyIndex === null;
    if (historyIndex !== null) {
      const returnsToCurrent = historyIndex === state.exchanges.length - 1;
      view('next').textContent = returnsToCurrent
        ? (state.status === 'active' ? 'Voltar à pergunta atual' : 'Voltar à entrevista')
        : 'Próxima pergunta';
    }
  }

  function render() {
    const status = state?.status;
    const active = status === 'active';
    const reviewed = status === 'approved';
    const showQuestion = active || historyIndex !== null;
    view('hero').hidden = showQuestion;
    view('shortcuts').hidden = showQuestion;
    view('position').textContent = `Pergunta ${(historyIndex ?? state?.exchanges.length ?? 0) + 1}`;
    view('empty-history').hidden = Boolean(state?.exchanges.length) || !showQuestion;
    view('start').hidden = Boolean(state);
    view('pause').hidden = !active || historyIndex !== null;
    if (state && !showQuestion) {
      const paused = status === 'paused';
      view('title').textContent = paused ? 'Vamos continuar?' : reviewed ? 'Perfil aprovado' : 'Revise seu perfil';
      view('description').textContent = paused ? 'Retome a conversa de onde parou.'
        : reviewed ? 'Explore vagas e prepare seu currículo para cada oportunidade.'
        : 'Confira as informações da entrevista antes de aprovar.';
    }
    const finished = !showQuestion && (reviewed || status === 'review');
    const tools = view('tools');
    const actions = view('actions');
    const reviewParent = finished ? actions : tools;
    if (view('review').parentElement !== reviewParent) {
      reviewParent.prepend(view('review'), view('approve'));
    }
    const importParent = showQuestion || finished ? tools : actions;
    if (view('import').parentElement !== importParent) importParent.append(view('import'));
    view('review').classList.toggle('btn-primary', finished && !state.prepared);
    view('review').classList.toggle('btn-ghost', !finished || Boolean(state.prepared));
    view('current').hidden = !showQuestion;
    view('resume').hidden = !state?.question || active || historyIndex !== null;
    view('review').hidden = !state || historyIndex !== null;
    view('review').textContent = reviewed ? 'Rever resumo' : 'Revisar resumo';
    view('approve').hidden = status !== 'review' || !state?.prepared || historyIndex !== null;
    renderNavigation();
    renderPrompt();
    renderHistory(state?.exchanges ?? []);
    if (reviewed) output.textContent = 'Perfil aprovado para a busca.';
    else if (status === 'paused') output.textContent = state.draft.trim()
      ? 'Entrevista pausada. Sua resposta em rascunho foi salva.'
      : 'Entrevista pausada. Você pode retomar daqui.';
    else if (status === 'review') output.textContent = state.prepared
      ? 'Revisão salva. Aprove o perfil para liberar a busca.'
      : 'Seu resumo está pronto para revisão.';
    else output.textContent = '';
  }

  function renderHistory(exchanges) {
    function exchangeItem(exchange) {
      const item = document.createElement('li');
      const prompt = document.createElement('strong');
      const reply = document.createElement('p');
      prompt.textContent = exchange.question;
      reply.textContent = exchange.answer ?? 'Pergunta pulada.';
      item.append(prompt, reply);
      return item;
    }

    const recent = exchanges.slice(-3);
    const older = exchanges.slice(0, -3);
    const recentList = view('history');
    recentList.replaceChildren(...recent.map(exchangeItem));
    view('recent').hidden = !recent.length;
    view('older').replaceChildren(...older.map(exchangeItem));
    view('archive').hidden = !older.length;
    view('archive-count').textContent = older.length;
  }

  async function update(action, extra = {}) {
    answer.readOnly = true;
    view('choices').disabled = true;
    try {
      const response = await apiFetch(api, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, revision: state?.revision, ...extra }),
      });
      state = response.interview;
      render();
    } finally {
      answer.readOnly = false;
      view('choices').disabled = false;
    }
  }

  async function perform(operation) {
    if (busy) return;
    dictation.cancel();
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
      renderNavigation();
    }
  }

  async function shiftHistory(direction) {
    const current = state.exchanges.length;
    const next = (historyIndex ?? current) + direction;
    if (next < 0 || next > current) return;
    if (historyIndex === null && state.status === 'active') {
      const draft = pendingAnswer();
      if (draft !== state.draft) await update('draft', { draft });
    } else if (revising()) {
      revisionDraft = pendingAnswer();
    }
    historyIndex = next === current ? null : next;
    render();
    restoreDraft();
    if (historyIndex !== null || state.status === 'active') question.focus();
    else view('review').focus();
  }

  async function submitAnswer(reply, skip = false) {
    let action = skip ? 'skip' : 'answer';
    if (revising()) action = 'revise';
    const useAi = !skip && displayedPrompt().ai_allowed && aiAvailable() && aiAllowed();
    await update(action, {
      answer: reply, use_ai: Boolean(useAi),
    });
    historyIndex = null;
    revisionDraft = undefined;
    render();
    restoreDraft();
    if (state.status === 'active') question.focus();
    else view('review').focus();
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
      if (historyIndex === null ? state?.status !== 'active' : !revising()) return;
      const reply = pendingAnswer();
      if (!reply.trim()) {
        throw new Error(displayedPrompt()?.choices?.length ? 'Marque uma opção ou pule a pergunta.' : 'Escreva uma resposta ou pule a pergunta.');
      }
      await submitAnswer(reply);
    });
  };
  view('skip').onclick = () => perform(() => submitAnswer('', true));
  view('previous').onclick = () => perform(() => shiftHistory(-1));
  view('next').onclick = () => perform(() => shiftHistory(1));
  view('pause').onclick = () => perform(() => update('pause', { draft: pendingAnswer() }));
  view('resume').onclick = () => perform(async () => {
    await update('resume');
    restoreDraft();
    focusResponse();
  });
  view('review').onclick = () => perform(async () => {
    if (state.status === 'active') await update('finish', { draft: pendingAnswer() });
    else if (state.status === 'paused') await update('finish');
    onReview(state, async () => {
      if (state.status === 'review') await update('prepare');
    });
  });
  view('approve').onclick = () => perform(async () => {
    await onApprove();
    await update('approve');
  });

  state = (await apiFetch(api)).interview;
  render();
  restoreDraft();
  return render;
}

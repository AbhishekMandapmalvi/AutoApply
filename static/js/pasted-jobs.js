import { revealBelowNavbar } from './layout.js';
import { apiFetch, escHtml as esc } from './api.js';

const endpoint = '/api/assistant/pasted-jobs';
const get = id => document.getElementById('pasted-' + id);
const priorities = { required: 'Obrigatório', preferred: 'Desejável', unclear: 'Prioridade em aberto' };
const screens = { 'pt-BR': 'Português', en: 'Inglês', original: 'Idioma original dos fatos' };
const json = payload => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(payload),
});

function linkToSource(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : '';
  } catch {
    return '';
  }
}

const details = (summary, contents) => `<details><summary>${esc(summary)}</summary>${contents}</details>`;
const pastedEvidence = item => `<li><p>${esc(item.quote || item.excerpt)}</p><small>Fato ${esc(item.fact_id)}${item.source ? ' · ' + esc(item.source) : ''}</small>${item.context ? details('Ler o fato completo', `<p>${esc(item.context)}</p>`) : ''}</li>`;

function renderRequirements(assessment) {
  const requirements = assessment.requirements;
  const missingRequired = requirements.filter(item => item.priority === 'required' && item.status === 'no_evidence');
  get('gaps').textContent = missingRequired.length
    ? `Sem evidência para ${missingRequired.length} de ${requirements.filter(item => item.priority === 'required').length} requisitos obrigatórios.`
    : 'Nenhuma lacuna obrigatória foi identificada na análise.';
  get('requirements').innerHTML = requirements.map(item => {
    const supported = item.status === 'supported';
    const missing = !supported && item.priority === 'required';
    return `<li class="pasted-requirement${missing ? ' pasted-missing' : ''}">
      <strong>${priorities[item.priority] || priorities.unclear} · ${supported ? 'Evidência encontrada' : 'Sem evidência'}</strong>
      <p>${esc(item.text)}</p>
      ${supported ? details('Ver fatos de apoio', `<ul>${item.evidence.map(pastedEvidence).join('')}</ul>`) : ''}
    </li>`;
  }).join('');
}

function renderDraft(state) {
  const draft = state.draft;
  if (!draft) return;
  get('draft-notice').textContent = `${screens[draft.content_language || draft.language] || ''}. Confira os trechos de origem e selecione os itens para exportar.`;
  get('draft-header').innerHTML = `<p><strong>${esc(draft.name)}</strong></p><p>${draft.contacts.map(esc).join(' · ')}</p>`;
  const groups = new Map();
  draft.claims.forEach((claim, index) => {
    const section = claim.section || 'other';
    if (!groups.has(section)) groups.set(section, []);
    groups.get(section).push([claim, index]);
  });
  get('claims').innerHTML = [...groups.entries()].map(([section, claims]) => `<section>
    <h5>${esc(section)}</h5>
    ${claims.map(([claim, index]) => `<article class="pasted-claim">
      <label><input type="checkbox" name="pasted-claim" value="${index}" aria-label="Incluir item ${index + 1}" ${!state.approved || state.selected_claims.includes(index) ? 'checked' : ''}> Incluir item</label>
      ${claim.heading ? `<p><strong>${esc(claim.heading)}</strong></p>` : ''}
      ${claim.details ? `<p>${esc(Array.isArray(claim.details) ? claim.details.join(' · ') : claim.details)}</p>` : ''}
      <p>${esc(claim.text)}</p>
      ${details('Comparar com fatos de origem', `<ul>${claim.evidence.map(pastedEvidence).join('')}</ul>`)}
    </article>`).join('')}
  </section>`).join('');
}

export function bindPastedJobs({save, onNavigate, onState, onBusy, announce, aiAvailable, aiAllowed, contactsReady}) {
  let state;
  let step = 'compare';
  let editing = true;
  let busy = false;
  const fields = ['title', 'company', 'url', 'description'];
  const value = key => get(key).value.trim();
  const readFields = () => Object.fromEntries(fields.map(key => [key, value(key)]));
  const selected = () => [...get('claims').querySelectorAll('input:checked')].map(node => Number(node.value)).sort((a, b) => a - b);
  const matchesEditor = () => fields.every(key => value(key) === (state?.job[key] || '').trim());
  const analyzed = () => Boolean(state?.assessment) && matchesEditor() && !editing;
  const hasDraft = () => analyzed() && Boolean(state?.draft);

  function message(text, inHistory = false) {
    get('message').textContent = step === 'resume' ? '' : text;
    get('draft-message').textContent = step === 'resume' ? text : '';
    if (inHistory) announce(text);
  }

  function updateDownloads() {
    const selection = selected();
    const currentDraft = hasDraft();
    get('downloads').hidden = !currentDraft || !state.approved || String(selection) !== String(state.selected_claims);
    get('approve').disabled = busy || !currentDraft || !selection.length;
  }

  function syncStep() {
    const current = analyzed();
    const draft = hasDraft();
    get('job').dataset.step = step;
    get('job-title').textContent = step === 'resume' ? 'Revisar currículo' : current ? 'Comparar vaga' : 'Colar vaga';
    get('job-form').hidden = current;
    get('cv-link').hidden = step === 'resume';
    get('result').hidden = !current;
    get('draft-action').hidden = !current || draft;
    get('continue-action').hidden = !draft || step !== 'compare';
    get('draft-review').hidden = !draft || step !== 'resume';
    get('settings').hidden = aiAvailable() && aiAllowed('assessment');
    get('analysis-permission').hidden = !aiAvailable() || aiAllowed('assessment');
    get('resume-permission').hidden = aiAvailable() && aiAllowed('resume');
    get('contact-setup').hidden = contactsReady();
    updateDownloads();
    onState({ hasAnalysis: current, hasDraft: draft });
  }

  function setStep(next) {
    if (next !== step) message('');
    step = next;
    syncStep();
  }

  function focusEditor(key = 'title') {
    const input = get(key);
    input.focus({ preventScroll: true });
    revealBelowNavbar(input);
  }

  function render() {
    if (analyzed()) {
      get('result-heading').textContent = [state.job.title, state.job.company].filter(Boolean).join(' · ');
      get('original').textContent = state.job.description;
      const url = linkToSource(state.job.url);
      get('open').hidden = !url;
      if (url) get('open').href = url;
      renderRequirements(state.assessment);
      renderDraft(state);
    }
    syncStep();
  }

  async function refresh() {
    const history = get('history');
    const result = await apiFetch(endpoint);
    const empty = new Option('Selecione uma vaga', '');
    history.replaceChildren(empty, ...result.jobs.map(job =>
      new Option([job.title, job.company].filter(Boolean).join(' · '), job.id)));
    history.value = state?.job.id || '';
    get('job-history').hidden = !result.jobs.length;
    syncStep();
  }

  function fill(job) {
    for (const key of fields) get(key).value = job[key] || '';
  }

  function clearAnalysis() {
    state = undefined;
    editing = true;
    get('history').value = '';
    get('claims').replaceChildren();
    render();
  }

  async function show(jobId) {
    state = await apiFetch(endpoint + '/' + jobId);
    fill(state.job);
    editing = !state.assessment;
    get('history').value = state.job.id;
    render();
  }

  function openDiscoveredJob(job) {
    if (busy || !job) return;
    clearAnalysis();
    fill({ ...job, url: job.web_original_url || job.original_url || job.apply_url });
    onNavigate('compare');
    const missing = job.description_status === 'missing';
    message(missing ? 'Abra a vaga e cole a descrição completa para analisar.' : 'Confira a descrição e clique em Analisar vaga.');
    focusEditor(missing ? 'description' : 'compare');
  }

  async function wait(response) {
    if (!response.task_id) return response;
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 1900));
      const status = await apiFetch('/api/assistant/tasks/' + response.task_id);
      if (status.state === 'completed') return status.result;
      if (status.state === 'failed') throw new Error(status.error);
    }
    throw new Error('A operação ainda está em andamento. Veja o histórico antes de tentar novamente.');
  }

  async function run(pending, operation, { inHistory = false } = {}) {
    if (busy) return;
    busy = true;
    onBusy(true);
    message(pending, inHistory);
    const buttons = [...get('job').querySelectorAll('button:not(:disabled)')];
    buttons.forEach(button => { button.disabled = true; });
    get('job-form').inert = true;
    get('result').inert = true;
    get('history').disabled = true;
    try {
      await operation();
    } catch (error) {
      message(error.message, inHistory);
    } finally {
      busy = false;
      buttons.forEach(button => { button.disabled = false; });
      get('job-form').inert = false;
      get('result').inert = false;
      get('history').disabled = false;
      onBusy(false);
      updateDownloads();
    }
  }

  get('edit').onclick = () => {
    onNavigate('compare', { focus: false });
    editing = true;
    render();
    message('Após editar o anúncio, analise esta versão antes de preparar o currículo.');
    focusEditor('description');
  };
  get('new').onclick = () => {
    clearAnalysis();
    fill({});
    onNavigate('compare', { focus: false });
    message('');
    focusEditor();
  };
  get('job-form').oninput = event => {
    if (state && fields.some(key => event.target === get(key)) && !matchesEditor()) clearAnalysis();
  };
  get('cv-link').onclick = event => {
    event.preventDefault();
    const heading = get('cv-title');
    heading.focus({ preventScroll: true });
    revealBelowNavbar(heading);
  };
  get('continue').onclick = () => onNavigate('resume');
  get('fetch-link').onclick = () => {
    const input = get('url');
    if (!input.value.trim()) {
      message('Cole o link da vaga para buscar a descrição.');
      input.focus();
      return;
    }
    if (!input.reportValidity()) return;
    return run('Buscando a descrição na fonte da vaga…', async () => {
      const result = await wait(await apiFetch(endpoint + '/from-link', json({ url: input.value })));
      clearAnalysis();
      fill(result);
      message('Descrição carregada. Confira o texto antes de analisar.');
    });
  };

  get('job-form').onsubmit = event => {
    event.preventDefault();
    const payload = readFields();
    return run('Analisando a descrição e comparando os fatos confirmados…', async () => {
      await save();
      if (!aiAvailable() || !aiAllowed('assessment')) {
        throw new Error('Configure a IA e autorize a comparação de vagas em Configurações.');
      }
      const result = await wait(await apiFetch(endpoint, json(payload)));
      await show(result.job_id);
      await refresh();
      onNavigate('compare');
      message('Análise concluída. Confira os requisitos e as lacunas.');
    });
  };
  get('history').onchange = event => {
    const id = event.target.value;
    if (!id) return;
    return run('Abrindo vaga…', async () => {
      await save();
      await show(id);
      onNavigate(hasDraft() ? 'resume' : 'compare');
      announce('');
      message(state.stale ? 'O perfil mudou. Analise a descrição com os fatos atuais.' : '');
    }, { inHistory: true });
  };
  get('prepare').onclick = () => {
    if (!analyzed()) return;
    if (!contactsReady()) {
      message('Preencha seu nome e e-mail para preparar o currículo.');
      get('contact-setup').querySelector('button').focus();
      return;
    }
    return run('Redigindo e conferindo os fatos do currículo…', async () => {
      await save();
      if (!aiAvailable() || !aiAllowed('resume')) {
        throw new Error('Configure a IA e autorize a redação de currículos em Configurações.');
      }
      const result = await wait(await apiFetch(endpoint + '/' + state.job.id + '/draft', json({})));
      await show(result.job_id);
      onNavigate('resume');
      message('Rascunho pronto. Revise os trechos de origem e escolha os itens para exportar.');
    });
  };
  get('claims').onchange = updateDownloads;
  get('approve').onclick = () => {
    if (!hasDraft()) return;
    const claims = selected();
    return run('Gerando PDF e DOCX dos itens revisados…', async () => {
      await save();
      const result = await wait(await apiFetch(endpoint + '/' + state.job.id + '/approve', json({ claims })));
      await show(result.job_id);
      message('Currículo aprovado. Os arquivos estão prontos para baixar.');
    });
  };
  get('downloads').onclick = event => {
    const format = event.target.dataset.pastedDownload;
    if (!format || !hasDraft() || get('downloads').hidden) return;
    return run('Preparando download…', async () => {
      await save();
      const response = await apiFetch(endpoint + '/' + state.job.id + '/download/' + format);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = 'curriculo.' + format;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      message('Download enviado ao navegador.');
    });
  };

  return { refresh, openDiscoveredJob, setStep, syncStep };
}

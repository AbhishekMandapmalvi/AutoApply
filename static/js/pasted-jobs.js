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
  get('draft-action').hidden = Boolean(draft);
  get('draft-review').hidden = !draft;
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

export function bindPastedJobs({save}) {
  let state;
  let busy = false;
  const message = text => { get('message').textContent = text; };
  const buttons = [...get('job').querySelectorAll('button')];
  const fields = ['title', 'company', 'url', 'description'];
  const selected = () => [...get('claims').querySelectorAll('input:checked')].map(node => Number(node.value)).sort((a, b) => a - b);

  function updateDownloads() {
    const selection = selected();
    get('downloads').hidden = !state?.approved || String(selection) !== String(state.selected_claims);
    get('approve').disabled = busy || !selection.length;
  }

  function render() {
    get('result').hidden = !state?.assessment;
    if (!state?.assessment) return;
    get('result-heading').textContent = [state.job.title, state.job.company].filter(Boolean).join(' · ');
    get('original').textContent = state.job.description;
    const url = linkToSource(state.job.url);
    get('open').hidden = !url;
    if (url) get('open').href = url;
    renderRequirements(state.assessment);
    renderDraft(state);
    updateDownloads();
  }

  async function refresh() {
    const history = get('history');
    const result = await apiFetch(endpoint);
    const empty = new Option('Selecione uma vaga', '');
    history.replaceChildren(empty, ...result.jobs.map(job =>
      new Option([job.title, job.company].filter(Boolean).join(' · '), job.id)));
    history.value = state?.job.id || '';
    get('job-history').hidden = !result.jobs.length;
  }

  function fill(job) {
    for (const key of fields) get(key).value = job[key] || '';
    get('analysis-consent').checked = false;
    get('draft-consent').checked = false;
  }

  async function show(jobId) {
    state = await apiFetch(`${endpoint}/${jobId}`);
    fill(state.job);
    get('history').value = state.job.id;
    render();
  }

  function openDiscoveredJob(job) {
    if (busy) return;
    state = undefined;
    fill({ ...job, url: job.web_original_url || job.original_url || job.apply_url });
    get('history').value = '';
    render();
    const missing = job.description_status === 'missing';
    message(missing ? 'Abra a vaga e cole a descrição completa para analisar.' : 'Confira a descrição e clique em Analisar vaga.');
    get('job').scrollIntoView({ block: 'start' });
    get(missing ? 'description' : 'analysis-consent').focus({ preventScroll: true });
  }

  async function wait(response) {
    if (!response.task_id) return response;
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 1900));
      const status = await apiFetch(`/api/assistant/tasks/${response.task_id}`);
      if (status.state === 'completed') return status.result;
      if (status.state === 'failed') throw new Error(status.error);
    }
    throw new Error('A operação ainda está em andamento. Consulte as vagas coladas antes de tentar de novo.');
  }

  async function run(pending, operation) {
    if (busy) return;
    busy = true;
    message(pending);
    buttons.forEach(button => { button.disabled = true; });
    get('history').disabled = true;
    try {
      await operation();
    } catch (error) {
      message(error.message);
    } finally {
      busy = false;
      buttons.forEach(button => { button.disabled = false; });
      get('history').disabled = false;
      updateDownloads();
    }
  }

  get('fetch-link').onclick = () => {
    const input = get('url');
    if (!input.value.trim()) {
      message('Cole o link da vaga para buscar a descrição.');
      input.focus();
      return;
    }
    if (!input.reportValidity()) return;
    return run('Buscando a descrição na fonte da vaga…', async () => {
      const result = await wait(await apiFetch(`${endpoint}/from-link`, json({ url: input.value })));
      fill(result);
      get('result').hidden = true;
      state = undefined;
      get('history').value = '';
      message('Descrição carregada. Confira o texto antes de analisar.');
    });
  };

  get('job-form').onsubmit = event => {
    event.preventDefault();
    return run('Analisando a descrição e comparando os fatos confirmados…', async () => {
      const payload = Object.fromEntries(fields.map(key => [key, get(key).value]));
      payload.consent = get('analysis-consent').checked;
      await save();
      const result = await wait(await apiFetch(endpoint, json(payload)));
      await show(result.job_id);
      await refresh();
      message('Análise concluída. Revise as evidências e as lacunas abaixo.');
    });
  };
  get('history').onchange = event => {
    if (!event.target.value) return;
    return run('Abrindo vaga…', async () => {
      await show(event.target.value);
      message(state.stale ? 'O perfil mudou. Analise a descrição de novo com os fatos atuais.' : 'Vaga aberta.');
    });
  };
  get('prepare').onclick = () => {
    if (!get('draft-consent').checked) {
      message('Autorize o uso da IA para preparar o rascunho.');
      get('draft-consent').focus();
      return;
    }
    return run('Redigindo e conferindo os fatos do currículo…', async () => {
      await save();
      const result = await wait(await apiFetch(`${endpoint}/${state.job.id}/draft`, json({ consent: true })));
      await show(result.job_id);
      message('Rascunho pronto para revisão.');
    });
  };
  get('claims').onchange = updateDownloads;
  get('approve').onclick = () => run('Gerando PDF e DOCX dos itens revisados…', async () => {
    const claims = selected();
    await save();
    const result = await wait(await apiFetch(`${endpoint}/${state.job.id}/approve`, json({ claims })));
    await show(result.job_id);
    message('Currículo aprovado. Os arquivos estão prontos para baixar.');
  });
  get('downloads').onclick = event => {
    const format = event.target.dataset.pastedDownload;
    if (!format) return;
    return run('Preparando download…', async () => {
      await save();
      const response = await apiFetch(`${endpoint}/${state.job.id}/download/${format}`);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = `curriculo.${format}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      message('Download enviado ao navegador.');
    });
  };

  return { refresh, openDiscoveredJob };
}

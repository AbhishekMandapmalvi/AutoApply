import { apiFetch, escHtml as esc } from './api.js';

const base = '/api/job-sources';
const get = id => document.getElementById(id);
const boards = ['ashby', 'smartrecruiters', 'workable'];
const keyed = new Set(['jsearch', 'serpapi']);
const labels = {
  jsearch: 'JSearch', serpapi: 'SerpApi', gupy: 'Gupy',
  greenhouse: 'Greenhouse', lever: 'Lever', ashby: 'Ashby',
  smartrecruiters: 'SmartRecruiters', workable: 'Workable',
  web: 'Busca na web', alert: 'Alerta importado', manual: 'Link importado', criteria: 'Critérios da busca',
};
const states = {ok: 'Concluída', partial: 'Parcial', skipped: 'Ignorada', error: 'Falhou', timeout: 'Tempo esgotado'};

export const sourceName = id => Object.hasOwn(labels, id) ? labels[id] : String(id ?? '');

export function safeJobLink(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.port && !url.username && !url.password ? url.href : '';
  } catch {
    return '';
  }
}

export function primaryJobLink(job, {preferOriginal = false} = {}) {
  const legacy = job.origin !== 'multisource' && !Array.isArray(job.sources);
  const links = legacy && (job.origin === 'web' || job.web_original_url || preferOriginal)
    ? [job.web_original_url, job.original_url, job.apply_url]
    : [job.apply_url, job.original_url, job.web_original_url];
  return links.map(safeJobLink).find(Boolean) || '';
}

function json(method, payload) {
  return {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)};
}

function quota(source) {
  return Number.isInteger(source.quota_remaining) ? 'Cota restante: ' + source.quota_remaining : '';
}

export function renderJobReport(report) {
  const box = get('job-search-report');
  box.hidden = !report;
  if (!report) {
    box.replaceChildren();
    return;
  }
  const quotaLabels = new Map(Array.from(document.querySelectorAll('[data-job-source-quota]'), label => [label.dataset.jobSourceQuota, label]));
  const sources = (report.sources || []).map(source => {
    const counts = [
      Number.isInteger(source.received) ? source.received + ' recebidas' : '',
      Number.isInteger(source.accepted) ? source.accepted + ' aproveitadas' : '',
      Number.isInteger(source.discarded) ? source.discarded + ' descartadas' : '',
    ].filter(Boolean);
    const name = source.label || sourceName(source.id);
    const balance = quota(source);
    const quotaLabel = quotaLabels.get(source.id);
    if (quotaLabel && balance) {
      quotaLabel.textContent = balance;
      quotaLabel.hidden = false;
    }
    return '<li><strong>' + esc(name) + '</strong> · ' + esc(states[source.state] || source.state)
      + (counts.length ? ' · ' + esc(counts.join(' · ')) : '') + (balance ? ' · ' + esc(balance) : '')
      + (source.message ? '<br><small>' + esc(source.message) + '</small>' : '') + '</li>';
  }).join('');
  const rounds = (report.rounds || []).map(round => '<li>' + esc(round) + '</li>').join('');
  const discarded = report.discarded || [];
  box.innerHTML = '<details class="disclosure"><summary>Resumo por fonte</summary>'
    + (sources ? '<ul class="job-report-list">' + sources + '</ul>' : '')
    + (rounds ? '<h3>Rodadas de busca</h3><ul>' + rounds + '</ul>' : '')
    + (discarded.length ? '<details><summary>Ver descartes (' + discarded.length + ')</summary><ul class="job-report-list">'
      + discarded.map(item => '<li><strong>' + esc(item.title || 'Sem título') + '</strong>'
        + ' · ' + esc(sourceName(item.source)) + '<br>' + esc(item.reason) + '</li>').join('')
      + '</ul></details>' : '')
    + '</details>';
}

export function bindJobSources({run, beforeRequest, onImported, onVariants}) {
  const sourceOptions = get('job-source-options');
  const sourceForm = get('job-source-form');
  const settingsStatus = get('job-source-settings-status');
  const switches = get('job-source-switches');
  const draftReview = get('job-variant-review');
  const draft = get('job-variant-draft');
  const variantStatus = get('job-variant-status');
  let settingsLoaded = false;

  async function loadSettings() {
    settingsStatus.textContent = 'Carregando fontes…';
    try {
      const result = await apiFetch(base);
      switches.innerHTML = result.sources.map(source => {
        const id = esc(source.id);
        const status = keyed.has(source.id) ? (source.has_key ? 'Chave no cofre' : 'Chave pendente') : '';
        const balance = quota(source);
        return '<div class="job-source-option"><label><input type="checkbox" data-job-source="' + id
          + '" ' + (source.enabled ? 'checked' : '') + '><strong>' + esc(source.label || sourceName(source.id))
          + '</strong></label>'
          + (status ? '<small class="text-dim" data-job-key-status>' + esc(status) + '</small>' : '')
          + '<small class="text-dim" data-job-source-quota="' + id + '"' + (balance ? '' : ' hidden')
          + '>' + esc(balance) + '</small>'
          + (keyed.has(source.id) && source.has_key
            ? '<button type="button" class="btn btn-ghost" data-drop-source-key="' + id + '"><i data-icon="trash-2"></i>Remover chave</button>' : '')
          + '</div>';
      }).join('');
      for (const name of boards) get('job-board-' + name).value = (result.boards?.[name] || []).join(', ');
      get('job-source-keys').hidden = !result.sources.some(source => keyed.has(source.id));
      sourceForm.hidden = false;
      settingsLoaded = true;
      settingsStatus.textContent = '';
    } catch (error) {
      settingsStatus.textContent = error.message;
    }
  }

  sourceOptions.addEventListener('toggle', () => {
    if (sourceOptions.open && !settingsLoaded) loadSettings();
  });
  sourceForm.addEventListener('submit', event => {
    event.preventDefault();
    run(async () => {
      const enabled = Object.fromEntries([...switches.querySelectorAll('[data-job-source]')]
        .map(input => [input.dataset.jobSource, input.checked]));
      const lists = Object.fromEntries(boards.map(name => [
        name, get('job-board-' + name).value.split(',').map(item => item.trim()).filter(Boolean),
      ]));
      await beforeRequest();
      await apiFetch(base, json('PUT', {enabled, boards: lists}));
      settingsStatus.textContent = 'Fontes salvas.';
    });
  });
  switches.addEventListener('click', event => {
    const button = event.target.closest('[data-drop-source-key]');
    if (!button) return;
    const id = button.dataset.dropSourceKey;
    if (!keyed.has(id)) return;
    run(async () => {
      await apiFetch(base + '/' + id + '/credential', {method: 'DELETE'});
      button.closest('.job-source-option').querySelector('[data-job-key-status]').textContent = 'Chave pendente';
      button.remove();
      settingsStatus.textContent = 'Chave removida do cofre.';
    });
  });

  async function loadManualLinks() {
    const list = get('job-manual-links');
    const status = get('job-manual-status');
    list.replaceChildren();
    status.textContent = 'Preparando links…';
    try {
      await beforeRequest();
      const result = await apiFetch(base + '/manual');
      list.innerHTML = result.links.map(({label, url}) => {
        const href = safeJobLink(url);
        return href ? '<a class="btn btn-ghost" href="' + esc(href)
          + '" target="_blank" rel="noopener noreferrer">Abrir no ' + esc(label) + '</a>' : '';
      }).join('');
      status.textContent = list.childElementCount ? '' : 'Informe um cargo nas Preferências para preparar os links.';
    } catch (error) {
      status.textContent = error.message;
    }
  }
  const manualSearch = get('job-manual-search');
  manualSearch.addEventListener('toggle', () => {
    if (manualSearch.open) loadManualLinks();
  });

  for (const [form, options] of [
    [get('job-import-link'), () => json('POST', {url: get('job-import-url').value.trim()})],
    [get('job-import-alert'), () => {
      const text = get('job-alert-text').value.trim();
      const file = get('job-alert-file').files[0];
      if (file && text) throw new Error('Envie um arquivo .eml ou cole um texto por vez.');
      if (text) return json('POST', {text});
      if (!file) throw new Error('Cole o conteúdo do alerta ou selecione um arquivo .eml.');
      const body = new FormData();
      body.append('file', file);
      return {method: 'POST', body};
    }],
  ]) {
    form.addEventListener('submit', event => {
      event.preventDefault();
      run(async () => {
        const request = options();
        await beforeRequest();
        const result = await apiFetch(base + '/import', request);
        if (result.job_ids?.length) form.reset();
        await onImported(result);
      });
    });
  }

  get('job-suggest-variants').addEventListener('click', () => run(async () => {
    await beforeRequest();
    variantStatus.textContent = 'Pedindo sugestões à IA…';
    try {
      const data = await apiFetch(base + '/suggest', json('POST', {}));
      draft.value = data.variants.join('\n');
      draftReview.hidden = !draft.value;
      variantStatus.textContent = draft.value ? '' : 'A IA não sugeriu termos adicionais.';
      if (draft.value) draft.focus();
    } catch (error) {
      variantStatus.textContent = error.message;
    }
  }));
  get('job-accept-variants').addEventListener('click', () => {
    const values = draft.value.split(/[\n,]+/).map(value => value.trim()).filter(Boolean);
    if (!values.length) return;
    onVariants(values);
    draftReview.hidden = true;
    variantStatus.textContent = 'Termos adicionados. Você pode editá-los no campo acima.';
    get('pref-search_variants-new').focus();
  });
  get('job-close-variants').addEventListener('click', () => {
    draftReview.hidden = true;
    get('job-suggest-variants').focus();
  });
}

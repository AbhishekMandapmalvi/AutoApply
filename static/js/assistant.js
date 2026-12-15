import { revealBelowNavbar } from './layout.js';
import { createAutosaver } from './autosave.js';
import { apiFetch, escHtml as esc } from './api.js';
import { aiFields, readAI, bindAI, testAI, credentialStatus } from './ai-config.js';
import { bindChatGPT } from './chatgpt-config.js';
import { bindPastedJobs } from './pasted-jobs.js';
import { bindInterview } from './interview.js';
import { bindJobSources, primaryJobLink, renderJobReport, safeJobLink, sourceName } from './job-sources.js';
import { openImportReview } from './import-review.js';
import { activityEditor, collectActivities, changeActivity } from './activities.js';
import { loadMobility, readMobility, setWorkModes, mobilitySummary, bindMobility, geographyLabels, compareGeography } from './mobility.js';

let config, entries = [], jobs = [], busy = false;
let previewUrl, renderInterview, pastedJobs, chatgptSettings;
let jobsView = 'search', lastSearch;
let activePage='conversation', cities=[], sourceNames={};
let generationConstraints=[], contactNotes=[];
const $ = id => document.getElementById(id);

function readAIConsent() {
  return Object.fromEntries([...document.querySelectorAll('[data-ai-consent]')]
    .map(input => [input.dataset.aiConsent, input.checked]));
}
function describeWebSearch() {
  const configured = config.llm.web_search_available;
  const ready = configured && config.ai_consent.web_search;
  const notice = $('assistant-web-availability');
  notice.hidden = ready;
  notice.textContent = configured ? 'A busca na web precisa da sua autorização.'
    : config.llm.provider === 'chatgpt'
      ? 'Para buscar na web, conecte o ChatGPT com um modelo compatível.'
      : 'A busca na web exige um modelo compatível da OpenAI.';
  $('assistant-web-settings').hidden = ready;
}
function setAIStatus(available, hydrateConsent = true) {
  const indicator = $('nav-ai-indicator');
  indicator.textContent = available
    ? (config.llm.provider === 'chatgpt' ? 'IA usa o plano do ChatGPT' : 'IA configurada')
    : 'IA não configurada';
  indicator.classList.toggle('available', Boolean(available));
  for (const input of document.querySelectorAll('[data-ai-consent]')) {
    if (hydrateConsent) input.checked = config.ai_consent[input.dataset.aiConsent];
  }
  describeWebSearch();
}
const statuses = {saved:'Nova', skipped:'Não tenho interesse', selected:'Quero me candidatar', resume_prepared:'Currículo pronto', applied:'Candidatura enviada', response_received:'Resposta recebida', interview:'Entrevista', rejected:'Rejeitada', accepted:'Contratado'};
const categories = {experience:'Experiência profissional', education:'Formação acadêmica', project:'Projeto', skill:'Competência', language:'Idioma', certification:'Certificação', research:'Pesquisa / monitoria / publicação', other:'Outras informações'};
const profileContacts = [
  ['first_name','Nome'], ['last_name','Sobrenome'], ['email','E-mail'],
  ['phone_country_code','DDI'], ['phone','Telefone'],
  ['city','Cidade'], ['state','Estado'], ['country','País'],
];
const profileLinks = [
  ['linkedin_url','LinkedIn'], ['github_url','GitHub'], ['portfolio_url','Portfólio'],
  ['professional_links','Outros links profissionais','list'],
];
const contacts = [...profileContacts, ...profileLinks];
const preferences = [
  ['job_titles','Cargos desejados','list'], ['areas','Áreas de atuação','list'],
  ['keywords_include','Palavras-chave desejadas','list'], ['keywords_exclude','Palavras-chave excluídas','list'],
  ['experience_levels','Senioridade','list'], ['locations','Localizações','list'],
  ['countries','Países desejados','list'], ['work_modes','Modalidades','list'],
  ['weekly_hours','Horas por semana','number'], ['employment_types','Jornada','list'],
  ['salary_min','Salário mínimo','number'], ['contract_types','Tipos de contrato','list'],
  ['accepted_languages','Idiomas aceitos','list'], ['willing_to_relocate','Disponível para realocação','bool'],
  ['needs_sponsorship','Precisa de patrocínio de visto','bool'], ['remote_only','Apenas remoto confirmado quando publicado','check'],
  ['resume_language','Idioma dos títulos do currículo','language'], ['greenhouse_boards','Boards Greenhouse','list'],
  ['lever_boards','Boards Lever','list'], ['max_results','Vagas por busca (1–100)','number'],
];
const fieldHints = {
  'pref-job_titles': 'Adicionar cargo',
  'pref-contract_types': 'CLT, PJ, estágio…',
  'pref-company_blacklist': 'Adicionar empresa',
  'pref-search_variants': 'Adicionar termo de busca',
  'contact-professional_links': 'https://',
  'contact-phone_country_code': '+55',
  'contact-phone': '(00) 00000-0000',
  'contact-email': 'nome@exemplo.com',
};
const fields = [['category','Categoria','category'],['organization','Empresa / instituição'],['title','Cargo / curso / projeto'],['start_date','Data de início'],['end_date','Conclusão ou previsão'],['location','Localização'],['experience_type','Modalidade da experiência'],['technologies','Tecnologias confirmadas','list'],['url','Link'],['proficiency','Nível de proficiência'],['text','Responsabilidade, resultado ou informação confirmada','text']];
const split = value => value.split(',').map(x=>x.trim()).filter(Boolean);
const pageTitles = {
  conversation: 'Conversa', profile: 'Meu perfil', preferences: 'Preferências de vagas',
  jobs: 'Vagas e candidaturas', settings: 'Configurações',
};
const {pending: dirty, mark: markDirty, flush: save} = createAutosaver(persistChanges, showSaveStatus);
const basicPrefs = preferences.filter(f=>['job_titles','contract_types','salary_min'].includes(f[0]));
const extraPrefs = preferences.filter(f=>!['job_titles','contract_types','locations','work_modes','remote_only','countries','willing_to_relocate','salary_min','greenhouse_boards','lever_boards','max_results'].includes(f[0]));
const searchPrefs = [['search_variants','Variações de cargos e termos de busca','list'],['radius_km','Raio da busca (km)','number'],preferences.find(item => item[0] === 'max_results')];
const boardPrefs = preferences.filter(f=>['greenhouse_boards','lever_boards'].includes(f[0]));
const jobFilters = ['assistant-filter', 'assistant-status-filter', 'assistant-geography-filter',
  'assistant-availability-filter', 'assistant-sort', 'job-filter-city', 'job-filter-mode',
  'job-filter-source', 'job-filter-published'];
function factFields(e) {
  const common=fields.filter(f=>['category','text'].includes(f[0]));
  const keys={experience:['organization','title','start_date','end_date','location','experience_type','technologies'],education:['organization','title','start_date','end_date','location'],project:['title','technologies','url','start_date','end_date'],research:['organization','title','start_date','end_date','url'],skill:['title','technologies','proficiency'],language:['title','proficiency'],certification:['organization','title','end_date','url'],other:['title','url']}[e.category]||['title'];
  return [common[0],...keys.map(k=>fields.find(f=>f[0]===k)).map(f=>{
    let label=f[1],type=f[2];
    if(f[0]==='organization')label=e.category==='experience'?'Empresa do vínculo contratual':'Instituição';
    if(f[0]==='title')label=({experience:'Cargo',education:'Curso / formação',project:'Nome do projeto',language:'Idioma',skill:'Competência'})[e.category]||'Título';
    if(['start_date','end_date'].includes(f[0]))type=/^\d{4}-\d{2}$/.test(e[f[0]]||'')||!e[f[0]]?'month':undefined;
    return [f[0],label,type];
  }),common[1]];
}

function field(prefix, item, value) {
  const [key,label,type] = item, id = `${prefix}-${key}`;
  let control;
  if(type === 'bool') control = `<select id="${id}"><option value="">Não informado</option><option value="true" ${value===true?'selected':''}>Sim</option><option value="false" ${value===false?'selected':''}>Não</option></select>`;
  else if(type === 'check') control = `<input id="${id}" type="checkbox" ${value?'checked':''}>`;
  else if(type === 'language') control = `<select id="${id}">${Object.entries({auto:'Idioma detectado da vaga', 'pt-BR':'Português', en:'English'}).map(([k,v])=>`<option value="${k}" ${value===k?'selected':''}>${v}</option>`).join('')}</select>`;
  else if(type === 'category') control = `<select id="${id}">${Object.entries(categories).map(([k,v])=>`<option value="${k}" ${value===k?'selected':''}>${v}</option>`).join('')}</select>`;
  else if(type === 'text') control = `<textarea id="${id}">${esc(value||'')}</textarea>`;
  else if(type === 'list') return `<div class="assistant-list-field">
    <label for="${id}-new">${esc(label)}</label>
    <input id="${id}" type="hidden" value="${esc((value||[]).join(', '))}">
    <div class="assistant-chip-entry">
      <input id="${id}-new" placeholder="${fieldHints[id] || 'Adicionar item'}" data-chip-input="${id}">
      <button type="button" class="btn btn-ghost" data-chip-add="${id}" aria-label="Adicionar item em ${esc(label)}"><i data-icon="plus"></i></button>
    </div>
    <div class="assistant-chips" id="${id}-chips">${(value||[]).map(x=>`<span class="assistant-chip">${esc(x)}<button type="button" data-chip-remove="${id}" data-value="${esc(x)}" aria-label="Remover ${esc(x)}">×</button></span>`).join('')}</div>
  </div>`;
  else {
    const inputType = ['number', 'month'].includes(type) ? type : ({email: 'email', phone: 'tel', phone_country_code: 'tel'})[key] || 'text';
    control = `<input id="${id}" type="${inputType}" placeholder="${fieldHints[id] || ''}" value="${esc(value ?? '')}">`;
  }
  return `<label${type === 'text' ? ' class="field-wide"' : ''}>${esc(label)}${control}</label>`;
}
function readChips(el) {
  return [...new Set([...split(el.value), ...split($(el.id + '-new')?.value ?? '')])];
}
function read(prefix, specs) {
  const data = {};
  for(const [key,,type] of specs) {
    const el = $(`${prefix}-${key}`); if(!el)continue; const value = el.value.trim();
    data[key] = type==='list'?readChips(el):type==='number'?(value===''?null:Number(value)):type==='bool'?(value===''?null:value==='true'):type==='check'?el.checked:value;
  }
  return data;
}
function collectEntries(commitChips = true) {
  if (commitChips) commitChipInputs($('assistant-facts'));
  collectActivities($('assistant-facts'),entries);
  entries = entries.map((e,i)=>({...e,...read(`fact-${i}`,factFields(e)),confirmed:$(`fact-${i}-confirmed`).checked}));
}
const factIcons = {
  experience: 'briefcase-business', education: 'graduation-cap', project: 'folders',
  skill: 'badge-check', language: 'languages', certification: 'award', research: 'book-open',
};

function factSummary(entry) {
  const text = entry.text.trim().replace(/\s+/g, ' ');
  const excerpt = text.length > 66 ? text.slice(0, 65) + '…' : text;
  const title = entry.title || excerpt || entry.organization || 'Sem descrição';
  const descriptor = entry.organization && title !== entry.organization
    ? title + ' · ' + entry.organization
    : title;
  const dateMissing = ['experience', 'education', 'project', 'research'].includes(entry.category)
    && !entry.start_date && !entry.end_date;
  const notes = [entry.confirmed ? 'Confirmada' : 'Precisa de revisão'];
  if (dateMissing) notes.push('Sem datas');
  if (entry.category === 'experience' && !entry.organization) notes.push('Sem empresa');
  const activities = (entry.activities || []).map(activity => activity.title).join(', ');
  return `<i data-icon="${factIcons[entry.category] || 'notebook-text'}"></i>
    <span class="fact-title">
      <small>${esc(categories[entry.category] || 'Informação')}</small>
      ${esc(descriptor)}
      ${activities ? '<small>' + esc(activities) + '</small>' : ''}
    </span>
    <span class="fact-summary-note ${entry.confirmed ? 'confirmed' : ''}">${esc(notes.join(' · '))}</span>`;
}

function refreshFactSummaries() {
  $('assistant-confirm-all').hidden = !entries.some(entry => !entry.confirmed);
  document.querySelectorAll('[data-fact-summary]').forEach((summary, index) => {
    if (entries[index]) summary.innerHTML = factSummary(entries[index]);
  });
}

function showProfilePreferences() {
  const modes = [...document.querySelectorAll('#assistant-work-modes input:checked')]
    .map(input => ({remote: 'Remoto', hybrid: 'Híbrido', 'on-site': 'Presencial'})[input.value]);
  const current = read('pref', basicPrefs);
  const values = [
    ['Cargos', current.job_titles.join(', ')],
    ['Cidades', cities.join('; ')],
    ['Modalidades', modes.join(', ')],
    ['Contratos', current.contract_types.join(', ')],
    ['Salário mínimo', current.salary_min == null ? '' : Number(current.salary_min).toLocaleString('pt-BR')],
    ['Empresas bloqueadas', readChips($('pref-company_blacklist')).join(', ')],
  ];
  $('assistant-profile-preferences').innerHTML = values.filter(([, value]) => value)
    .map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('');
}

function showFacts() {
  $('assistant-facts').innerHTML = entries.map((entry, index) => `
    <details class="assistant-fact" ${entry.confirmed || entry.import_key ? '' : 'open'}>
      <summary data-fact-summary></summary>
      <p class="text-dim">Origem: ${esc(entry.source || 'manual')}</p>
      ${entry.source_excerpt ? '<details><summary>Trecho de origem</summary><pre>' + esc(entry.source_excerpt) + '</pre></details>' : ''}
      <div class="assistant-grid">
        ${factFields(entry).map(spec => field(`fact-${index}`, spec, entry[spec[0]])).join('')}
      </div>
      ${entry.date_notes?.length ? '<p class="text-dim">' + esc(entry.date_notes.join(' · ')) + '</p>' : ''}
      ${entry.category === 'experience' ? activityEditor(entry.activities || [], index, entry.organization) : ''}
      ${entry.proficiency_basis ? '<p>Proficiência: ' + esc(entry.proficiency_basis) + '</p>' : ''}
      <div class="profile-card-header">
        <label class="profile-check">
          <input id="fact-${index}-confirmed" type="checkbox" ${entry.confirmed ? 'checked' : ''}>
          Revisei e confirmo esta informação
        </label>
        <button class="btn btn-ghost" data-remove-fact="${index}"><i data-icon="trash-2"></i>Excluir</button>
      </div>
    </details>`).join('');
  refreshFactSummaries();
}

function showImportMetadata() {
  $('assistant-contact-notes').textContent = contactNotes.join('\n');
  $('assistant-profile-constraints').innerHTML = generationConstraints.map((rule, index) =>
    `<div class="profile-add-row">
      <label>${esc(rule.scope || 'Restrição')}<textarea data-profile-rule="${index}">${esc(rule.text)}</textarea></label>
      <button class="btn btn-ghost" type="button" data-remove-profile-rule="${index}"><i data-icon="trash-2"></i>Remover</button>
    </div>`
  ).join('');
}

function collectProfileRules() {
  document.querySelectorAll('[data-profile-rule]').forEach(input => {
    generationConstraints[Number(input.dataset.profileRule)].text = input.value;
  });
}

function message(text, error=false) {
  $('assistant-message').textContent = text;
  $('assistant-message').style.color = error?'var(--danger,#c22)':'';
}
async function action(fn) {
  if(busy) return;
  busy=true;
  const buttons = [...document.querySelectorAll('#screen-assistant button:not(:disabled)')];
  buttons.forEach(button => { button.disabled = true; });
  try { await fn(); } catch(e) { message(e.message,true); }
  finally {
    busy = false;
    buttons.forEach(button => { button.disabled = false; });
    pastedJobs?.syncStep();
  }
}
function showSaveStatus(state, error) {
  const status = $('assistant-save-status');
  $('assistant-retry-save').hidden = state !== 'error';
  status.toggleAttribute('data-error', state === 'error');
  status.textContent = {
    pending: 'Alterações pendentes.',
    saving: 'Salvando alterações…',
    saved: 'Alterações salvas',
    error: 'Não foi possível salvar. ' + (error?.message || 'Tente novamente.'),
  }[state];
}

async function persistChanges(pages) {
  const data = {};
  if (pages.has('profile')) {
    collectEntries(false);
    collectProfileRules();
    data.profile = {...read('contact', contacts), career_entries: entries,
      generation_constraints: generationConstraints, contact_notes: contactNotes,
      location_is_reference: $('contact-location-reference').checked};
  }
  if (pages.has('preferences')) {
    data.search_criteria = {...read('pref', [...basicPrefs, ...extraPrefs, ...searchPrefs]),
      mobility: readMobility(cities),
      work_modes: [...document.querySelectorAll('#assistant-work-modes input:checked')].map(input => input.value),
      remote_only: false};
    data.company_blacklist = readChips($('pref-company_blacklist'));
  }
  if (pages.has('jobs')) {
    data.search_criteria = {...(data.search_criteria || {}), ...read('pref', boardPrefs), source_names: sourceNames};
    data.bot = {min_match_score: Number($('assistant-min-score').value)};
  }
  if (pages.has('settings')) {
    data.llm = readAI('ai');
    if (document.activeElement === $('ai-api_key')) data.llm.api_key = '';
    data.ai_consent = readAIConsent();
  }
  await apiFetch('/api/assistant/config', {method: 'PUT', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(data)});
  if (data.llm?.api_key && $('ai-api_key').value.trim() === data.llm.api_key) $('ai-api_key').value = '';
  config = await apiFetch('/api/assistant/config');
  const consentUnchanged = data.ai_consent &&
    JSON.stringify(data.ai_consent) === JSON.stringify(readAIConsent());
  setAIStatus(config.llm.available, Boolean(consentUnchanged));
  renderInterview?.();
  $('assistant-key-status').textContent = credentialStatus(config.llm);
  if (pages.has('profile')) refreshFactSummaries();
  if (pages.has('preferences')) showProfilePreferences();
}
async function task(url, data={}) {
  const result = await apiFetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const deadline=Date.now()+180000;
  while(Date.now()<deadline) {
    await new Promise(resolve=>setTimeout(resolve,2200));
    const state = await apiFetch(`/api/assistant/tasks/${result.task_id}`);
    if(state.state==='failed') throw new Error(state.error);
    if(state.state==='completed') return state.result;
  }
  throw new Error('A operação está demorando. Atualize o histórico antes de tentar novamente.');
}
function showCities() {
  $('assistant-cities').innerHTML=cities.map((c,i)=>`<span class="assistant-chip">${esc(c)}<button type="button" data-remove-city="${i}" aria-label="Remover ${esc(c)}">×</button></span>`).join('');
  $('assistant-location-summary').textContent=mobilitySummary(cities);
}
function showJobCriteria() {
  const criteria = [
    ['briefcase-business', 'Cargos', readChips($('pref-job_titles')), 'Sem cargo definido'],
    ['map-pin', 'Localidades', cities, 'Sem cidade definida'],
    ['monitor', 'Modalidades', [...document.querySelectorAll('#assistant-work-modes input:checked')]
      .map(input => jobModeLabels[input.value]), 'A definir'],
  ];
  $('job-criteria').innerHTML = criteria.map(([icon, label, values, fallback]) => {
    const summary = values.length > 1 ? `${values[0]} +${values.length - 1}` : values[0] || fallback;
    return `<div><dt><i data-icon="${icon}"></i>${label}</dt>
      <dd title="${esc(values.join(', '))}">${esc(summary)}</dd></div>`;
  }).join('');
}

function showSources() {
  $('assistant-sources').innerHTML = boardPrefs.flatMap(([key]) => split($(`pref-${key}`).value)
    .map(board => `<span class="job-badge">${esc(sourceNames[`${key}:${board}`] || board)}
      · ${key.startsWith('greenhouse') ? 'Greenhouse' : 'Lever'}</span>`)).join('')
    || '<p>Nenhuma empresa cadastrada.</p>';
}
function jobExplanations(job) {
  const { match } = job;
  return `<details><summary><i data-icon="map-pin"></i>Mobilidade, visto e remuneração</summary>
    <p>${esc(match.eligibility.reasons.join(' '))}</p>
    <p>${esc(match.eligibility.immigration.message)}</p><p>${esc(match.eligibility.financial.message)}</p>
    <ul>${match.eligibility.pending.map(item => `<li>${esc(item.message)}</li>`).join('')}</ul>
    </details>
    <details><summary><i data-icon="target"></i>Compatibilidade e requisitos</summary><p>${esc(match.explanation)}</p>
    <p>${esc(match.recommendation)}</p>
    ${Object.entries({matches:'Correspondências', gaps:'Lacunas', blockers:'Possíveis eliminatórios', unknowns:'Conferência manual'})
      .map(([key, label]) => `<strong>${label}</strong><ul>${match[key].map(item =>
        `<li>${esc(item.replace(/^Evid[^ ]* [^:]+: /, 'Perfil confirmado: '))}</li>`)
        .join('') || '<li>Nenhum item identificado</li>'}</ul>`).join('')}
    <strong>Requisitos obrigatórios identificados</strong>
    <pre>${esc(job.required.join('\n') || 'Sem seção explícita identificada; confira a descrição')}</pre>
    <strong>Diferenciais identificados</strong><pre>${esc(job.preferred.join('\n') || 'Não identificados')}</pre>
    </details><details><summary><i data-icon="scroll-text"></i>Descrição completa</summary><pre>${esc(job.description)}</pre></details>`;
}

function renderExistingResumes(job) {
  if (!job.resumes.length) return '';
  return '<details><summary><i data-icon="file-text"></i>Currículos (' + job.resumes.length + ')</summary>' +
    job.resumes.map(resume => `<p>Versão ${resume.id} · ${esc(jobDate(resume.created_at))}</p>
      <div class="assistant-toolbar">
        <button class="btn btn-ghost" data-preview="${resume.id}"><i data-icon="eye"></i>Visualizar PDF</button>
        <button class="btn btn-ghost" data-download="${resume.id}" data-format="pdf"><i data-icon="download"></i>Baixar PDF</button>
        <button class="btn btn-ghost" data-download="${resume.id}" data-format="docx"><i data-icon="download"></i>Baixar DOCX</button>
        <button class="btn btn-ghost" data-download="${resume.id}" data-format="provenance"><i data-icon="file-search"></i>Fontes das afirmações</button>
      </div>`).join('') + '</details>';
}

const jobModeLabels = { remote: "Remoto", hybrid: "Híbrido", "on-site": "Presencial", onsite: "Presencial" };
const normalizeFilter = value => String(value || '').normalize('NFD').replace(/\p{Diacritic}/gu, '').toLocaleLowerCase('pt-BR');
const hasFullDescription = job => Boolean(job.description && !['missing','snippet'].includes(job.description_status));
const jobSources = job => [...new Set([...(job.sources || []), job.source, job.origin === 'web' ? 'web' : ''].filter(Boolean))];
const publicationDay = job => String(job.published_at || '').match(/^\d{4}-\d{2}-\d{2}(?=$|T)/)?.[0] || '';

function jobDate(value) {
  if (!value) return 'não informada';
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    const [year, month, day] = value.split('-');
    return [day, month, year].join('/');
  }
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.valueOf()) ? 'não informada' : timestamp.toLocaleDateString('pt-BR');
}

function renderJobCard(job) {
  const { id, match } = job;
  const web = job.origin === 'web' || Boolean(job.web_original_url);
  const missing = !hasFullDescription(job);
  const geography = match.eligibility;
  const original = primaryJobLink(job);
  const links = [...new Set([...(job.links || []), job.original_url, job.web_original_url]
    .map(safeJobLink).filter(link => link && link !== original))];
  const closed = job.availability === 'closed';
  const availability = closed ? 'Encerrada' : web
    ? (job.availability === 'listed' && job.url_status === 'verified' ? 'Listada na fonte' : 'Disponibilidade não confirmada')
    : job.url_status === 'verified' ? 'Link verificado' : 'Link não verificado';
  const linkStatus = job.link_confirmed === false ? 'Link não confirmado pela fonte' : '';
  const canVerify = job.source_supports_verification || (!web && ['greenhouse', 'lever'].includes(job.source));
  const confirmed = !closed && job.url_status === 'verified' && !linkStatus && (!web || job.availability === 'listed');
  const origins = jobSources(job).map(sourceName);
  if (job.source_label && !origins.includes(job.source_label)) origins.push(job.source_label);
  const hint = [!job.location && job.location_hint, !job.work_mode && jobModeLabels[job.work_mode_hint]].filter(Boolean).join(' · ');
  const published = publicationDay(job) ? jobDate(job.published_at) : job.published_label || 'não informada';
  return `<article class="card assistant-job" data-job-id="${id}" data-geography="${esc(geography.category)}">
    <header class="job-card-header">
      <div class="job-company-icon"><i data-icon="building-2"></i></div>
      <div>
        <h3>${esc(job.title)}</h3>
        <div class="job-metadata">
          <strong>${esc(job.company)}</strong>
          <span><i data-icon="map-pin"></i>${esc(job.location || 'Localização não informada')}</span>
          ${job.work_mode ? `<span><i data-icon="monitor"></i>${esc(jobModeLabels[job.work_mode] || job.work_mode)}</span>` : ''}
        </div>
      </div>
      <div class="job-score">
        <strong>${missing ? 'Sem nota' : `${esc(match.score)}/100`}</strong>
        <span>${missing ? 'Descrição incompleta' : 'Compatibilidade profissional'}</span>
        ${Number.isFinite(match.title_compatibility) ? `<span>Compatibilidade do cargo: ${match.title_compatibility}/100</span>` : ''}
      </div>
    </header>
    <div class="job-metadata job-badges">
      <span class="job-badge geographic-${esc(geography.category)}">${esc(geographyLabels[geography.category])}
        ${geography.country_tier ? ' · Tier ' + esc(geography.country_tier) : ''}</span>
      <span class="job-badge"><i data-icon="${confirmed ? 'badge-check' : 'circle-alert'}"></i>${availability}</span>
      ${linkStatus ? `<span class="job-badge">${linkStatus}</span>` : ''}
      ${published !== 'não informada' ? `<span><i data-icon="calendar-days"></i>${esc(published)}</span>` : ''}
    </div>
    ${hint ? `<p>Indicação na busca: ${esc(hint)}. Confira na fonte.</p>` : ''}
    ${missing ? '<p>Abra a vaga e cole o texto completo para comparar com seu perfil.</p>' : ''}
    ${job.description ? `<p class="job-excerpt">${esc(job.description.slice(0,300))}${job.description.length > 300 ? '…' : ''}</p>` : ''}
    <div class="assistant-toolbar job-card-actions">
      <button class="btn btn-primary" data-analyze-found="${id}">
        <i data-icon="${missing ? 'clipboard-paste' : 'file-text'}"></i>${missing ? 'Colar descrição completa' : 'Abrir vaga e currículo'}
      </button>
      ${original ? `<a class="btn btn-ghost" target="_blank" rel="noopener noreferrer" href="${esc(original)}"><i data-icon="external-link"></i>${job.is_direct === false ? 'Abrir link da fonte' : 'Abrir vaga'}</a>` : ''}
      ${canVerify ? `<button class="btn btn-ghost" data-verify="${id}"><i data-icon="badge-check"></i>Verificar link</button>` : ''}
      <select aria-label="Estado da candidatura" data-job-status="${id}">${Object.entries(statuses).map(([key,value]) =>
        `<option value="${key}" ${job.status === key ? 'selected' : ''}>${value}</option>`).join('')}</select>
    </div>
    <details>
      <summary><i data-icon="link"></i>${esc(origins.join(' · ') || 'Origem e links')}</summary>
      <p>Publicação: ${esc(published)} · Descoberta: ${esc(jobDate(job.discovered_at))}</p>
      <p>${esc(job.url_message)}${job.checked_at ? ' · Última consulta em ' + esc(jobDate(job.checked_at)) : ''}</p>
      ${links.length ? `<ul>${links.map(url =>
        `<li><a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(new URL(url).hostname)}</a></li>`).join('')}</ul>` : ''}
    </details>
    ${missing ? `<p>${esc(geography.reasons.join(' '))}</p>` : jobExplanations(job)}
    ${renderExistingResumes(job)}
  </article>`;
}

function renderJobs() {
  if (jobsView !== 'results' && jobsView !== 'history') return;
  const history = jobsView === 'history';
  const available = $('assistant-availability-filter').value;
  const candidates = history ? jobs : jobs.filter(job => lastSearch.ids.has(job.id) && job.availability !== 'closed');
  const query = normalizeFilter($('assistant-filter').value);
  const min = Number($('assistant-min-score').value);
  const status = $('assistant-status-filter').value;
  const geography = $('assistant-geography-filter').value;
  const sort = $('assistant-sort').value;
  const city = normalizeFilter($('job-filter-city').value);
  const mode = $('job-filter-mode').value;
  const published = $('job-filter-published').value;
  const sourcePicker = $('job-filter-source');
  const priorSource = sourcePicker.value;
  const sources = [...new Set(candidates.flatMap(jobSources))].sort((a,b) => sourceName(a).localeCompare(sourceName(b),'pt-BR'));
  sourcePicker.replaceChildren(new Option('Todas', ''), ...sources.map(id => new Option(sourceName(id), id)));
  sourcePicker.value = sources.includes(priorSource) ? priorSource : '';
  const source = sourcePicker.value;
  const preferred = job => Number(min > 0 && hasFullDescription(job) && job.match.score >= min);
  const shown = candidates.filter(job => (!status || job.status === status)
    && (!geography || job.match.eligibility.category === geography)
    && normalizeFilter(`${job.company} ${job.title}`).includes(query)
    && (!city || normalizeFilter([job.location, job.location_hint, job.city].filter(Boolean).join(' ')).includes(city))
    && (!mode || (job.work_mode || job.work_mode_hint || '').replace(/^onsite$/, 'on-site') === mode)
    && (!source || jobSources(job).includes(source))
    && (!published || publicationDay(job) >= published)
    && (!history || !available || (job.availability === 'closed') === (available === 'closed')))
    .sort((a, b) => {
      if (sort === 'professional' || (sort === 'recommended' && a.match.eligibility.category === b.match.eligibility.category)) {
        const above = preferred(b) - preferred(a);
        if (above) return above;
      }
      if (sort === 'recommended' && a.match.eligibility.category !== 'outside' && b.match.eligibility.category !== 'outside') {
        const priority = (b.web_priority || 0) - (a.web_priority || 0);
        if (priority) return priority;
      }
      return compareGeography(a, b, sort);
    });
  const count = shown.length === candidates.length
    ? `${shown.length} ${shown.length === 1 ? 'vaga' : 'vagas'}`
    : `${shown.length} de ${candidates.length} vagas`;
  const scope = history ? ' no histórico' : lastSearch.imported ? ' na importação' : ' na última busca';
  $('assistant-results-summary').textContent = candidates.length ? count + scope : '';
  if (candidates.length && !shown.length) $('assistant-list-filters').open = true;
  const empty = candidates.length ? 'Ajuste os filtros para ver mais vagas.'
    : history ? 'As vagas encontradas nas buscas ficam reunidas aqui.' : 'Tente ajustar seus cargos ou localidades antes de buscar novamente.';
  $('assistant-jobs').innerHTML = shown.map(renderJobCard).join('') ||
    `<div class="job-empty card">
      <i data-icon="${history && !candidates.length ? 'inbox' : 'search-x'}"></i>
      <h3>${history && !candidates.length ? 'Histórico de buscas vazio' : 'Nenhuma vaga encontrada'}</h3>
      <p>${empty}</p>
      <button type="button" class="btn btn-ghost" data-new-search><i data-icon="search"></i>Nova busca</button>
    </div>`;
}
function showJobsView(view, {focus = true} = {}) {
  const nav = $('job-navigation');
  const button = nav.querySelector('[data-job-view="' + view + '"]');
  if (button.hidden) return;
  jobsView = view;
  const history = view === 'history';
  document.querySelectorAll('[data-job-views]').forEach(pane => {
    pane.hidden = !pane.dataset.jobViews.split(' ').includes(view);
  });
  nav.querySelectorAll('[data-job-view]').forEach(item => {
    if (item === button) item.setAttribute('aria-current', history ? 'page' : 'step');
    else item.removeAttribute('aria-current');
  });
  $('assistant-list-title').textContent = history ? 'Histórico de vagas' : lastSearch?.imported ? 'Vagas importadas' : 'Resultados da busca';
  $('assistant-history-tools').hidden = !history;
  $('assistant-closed-filter').hidden = !history;
  const warnings = $('assistant-result-warnings');
  warnings.hidden = view !== 'results' || !lastSearch.errors.length;
  warnings.textContent = view === 'results' ? lastSearch.errors.join('\n') : '';
  renderJobReport(view === 'results' ? lastSearch.report : null);
  if (view === 'compare' || view === 'resume') pastedJobs?.setStep(view);
  renderJobs();

  if (focus && activePage === 'jobs') {
    const heading = view === 'search' ? $('web-search-title')
      : view === 'compare' || view === 'resume' ? $('pasted-job-title') : $('assistant-list-title');
    heading.focus({ preventScroll: true });
    revealBelowNavbar(nav);
  }
}

function showSearchResults(result, {imported = false} = {}) {
  lastSearch = { ids: new Set(result.job_ids), errors: result.errors || [], report: result.report, imported };
  $('job-navigation').querySelector('[data-job-view="results"]').hidden = false;
  showJobsView('results');
}

function updateJobSteps({hasAnalysis, hasDraft}) {
  $('job-navigation').querySelector('[data-job-view="compare"] span').textContent = hasAnalysis ? 'Comparar' : 'Colar vaga';
  $('job-navigation').querySelector('[data-job-view="resume"]').hidden = !hasDraft;
}

async function refresh() {jobs=(await apiFetch('/api/assistant/jobs')).jobs;renderJobs();}
async function download(id,format,preview=false) {
  const response=await apiFetch(`/api/assistant/resumes/${id}/${format}${preview?'?preview=1':''}`);
  const url=URL.createObjectURL(await response.blob());
  if(preview) {if(previewUrl)URL.revokeObjectURL(previewUrl);previewUrl=url;$('assistant-pdf-frame').src=url;$('assistant-preview').showModal();}
  else {const a=document.createElement('a');a.href=url;a.download=`resume-${id}.${format==='provenance'?'json':format}`;a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);}
}
export async function loadAssistant(page='conversation') {
  const navigating = activePage !== page;
  if (navigating) {
    message('');
    window.scrollTo(0, 0);
  }
  activePage=page;
  document.querySelectorAll('[data-assistant-page]').forEach(el=>el.hidden=el.dataset.assistantPage!==page);
  $('assistant-title').textContent = pageTitles[page] || pageTitles.profile;
  try {
    if (config && navigating && dirty.size) await save().catch(() => {});
    if(!config) {
      config=await apiFetch('/api/assistant/config'); entries=config.profile.career_entries;
      generationConstraints=config.profile.generation_constraints||[];contactNotes=config.profile.contact_notes||[];
      $('contact-location-reference').checked=!!config.profile.location_is_reference;
      showImportMetadata();
      const contactField = spec => field('contact', spec, config.profile[spec[0]]);
      $('assistant-contact').innerHTML = profileContacts.map(contactField).join('');
      $('assistant-contact-links').innerHTML = profileLinks.map(contactField).join('');
      $('assistant-preferences').innerHTML=basicPrefs.map(f=>field('pref',f,config.search_criteria[f[0]])).join('')+field('pref',['company_blacklist','Empresas bloqueadas','list'],config.company_blacklist);
      $('job-search-preference-fields').innerHTML = searchPrefs.map(f => field('pref', f, config.search_criteria[f[0]])).join('');
      const advanced = extraPrefs.filter(([key]) => key !== 'needs_sponsorship');
      $('assistant-extra-preferences').innerHTML = advanced.map(spec => field('pref', spec, config.search_criteria[spec[0]])).join('');
      const sponsorship = extraPrefs.find(([key]) => key === 'needs_sponsorship');
      $('assistant-general-sponsorship').innerHTML = field('pref', sponsorship, config.search_criteria.needs_sponsorship);
      $('assistant-boards').innerHTML=boardPrefs.map(f=>field('pref',f,config.search_criteria[f[0]])).join('');
      cities=[...config.search_criteria.mobility.direct_locations];
      loadMobility(config.search_criteria,config.profile);
      const mobility = config.search_criteria.mobility;
      $('assistant-international-preferences').open = Boolean(mobility.destinations.length
        || mobility.international_relocation === true || mobility.citizenship_countries.length
        || mobility.valid_passport_countries.length || mobility.work_authorization_countries.length
        || mobility.sponsorship_countries.length);
      showProfilePreferences();
      sourceNames={...(config.search_criteria.source_names||{})};
      $('assistant-ai').innerHTML=aiFields(config.llm,'ai');
      setAIStatus(config.llm.available);
      $('assistant-key-status').textContent=credentialStatus(config.llm);
      bindAI('ai', text => {
        $('assistant-key-status').textContent = text;
        $('assistant-test-status').textContent = 'Configuração alterada. Teste novamente.';
        $('assistant-test-details').hidden = true;
        $('chatgpt-capabilities').hidden = true;
      });
      chatgptSettings = bindChatGPT({
        beforeChange: save,
        onSessionChange: async () => {
          await save();
          config = await apiFetch('/api/assistant/config');
          setAIStatus(config.llm.available, false);
          renderInterview?.();
          $('assistant-test-status').textContent = 'Conexão não testada.';
          $('assistant-test-details').hidden = true;
          $('chatgpt-capabilities').hidden = true;
        },
      });
      $('assistant-min-score').value=config.bot.min_match_score;
      $('assistant-new-category').innerHTML=Object.entries(categories).map(([k,v])=>`<option value="${k}">${v}</option>`).join('');
      $('assistant-status-filter').insertAdjacentHTML('beforeend',Object.entries(statuses).map(([k,v])=>`<option value="${k}">${v}</option>`).join(''));
      showFacts(); showCities();showSources(); initEvents();
      pastedJobs = bindPastedJobs({
        save,
        onNavigate: showJobsView,
        onState: updateJobSteps,
        onBusy: working => { $('job-navigation').inert = working; },
        announce: message,
        statusLabels: statuses,
        onStatusChanged: refresh,
        aiAvailable: () => config.llm.available,
        aiAllowed: operation => config.ai_consent[operation],
        contactsReady: () => Boolean(($('contact-first_name').value.trim()
          || $('contact-last_name').value.trim()) && $('contact-email').value.trim()),
      });
    }
    if (!renderInterview) {
      renderInterview = await bindInterview({
        beforeStart: save,
        onImport: () => {
          $('screen-assistant').dispatchEvent(new Event('assistant-open-profile-import'));
        },
        onReview: reviewInterview,
        onApprove: save,
        aiAvailable: () => config.llm.available,
        aiAllowed: () => config.ai_consent.interview && readAIConsent().interview,
      });
    }
    if (page === 'jobs') showJobCriteria();
    await Promise.all([refresh(), page === 'jobs' ? pastedJobs.refresh() : null,
      page === 'settings' ? chatgptSettings.open() : null]);
  } catch(e) {message(e.message,true);}
}
function applyReviewedProfile(review) {
  collectProfileRules();
  const updated=new Map((review.updates||[]).map(e=>[e.id,e]));entries=entries.map(e=>updated.get(e.id)||e);
  const replaced=new Set(review.replace_ids||[]);entries=entries.filter(e=>!replaced.has(e.id));
  const keys=new Set(entries.map(e=>e.import_key||e.id));
  entries.push(...review.entries.filter(e=>!keys.has(e.import_key||e.id)));
  for(const [key,value]of Object.entries(review.contacts)){const input=$(`contact-${key}`);if(input)input.value=value;}
  if(review.contacts.city)$('contact-location-reference').checked=!!review.location_is_reference;
  const ruleIds=new Set(generationConstraints.map(c=>c.id));generationConstraints.push(...review.constraints.filter(c=>!ruleIds.has(c.id)));
  contactNotes=[...new Set([...contactNotes,...review.contact_notes])];
  showFacts();showImportMetadata();markDirty('profile');
}

function applyInterviewPreferences(values) {
  if (!Object.keys(values).length) return;
  for (const [key, value] of Object.entries(values)) {
    if (key === 'direct_locations') cities = value;
    else if (key === 'work_modes') setWorkModes(value);
    else if (key === 'salary_min') $('pref-salary_min').value = value;
    else if (key.endsWith('_countries')) $('mobility-' + key).value = value.join(', ');
    else {
      const spec = preferences.find(([name]) => name === key);
      $('pref-' + key).closest('.assistant-list-field, label').outerHTML = field('pref', spec, value);
    }
  }
  showCities();
  markDirty('preferences');
}

function reviewInterview(state, done) {
  collectEntries();
  const currentContacts = read('contact', contacts);
  const currentPreferences = {
    ...readMobility(cities),
    ...read('pref', [...basicPrefs, ...extraPrefs]),
    work_modes: dirty.has('preferences')
      ? [...document.querySelectorAll('#assistant-work-modes input:checked')].map(input => input.value)
      : config.search_criteria.work_modes,
  };
  openImportReview({
    mode: 'interview',
    source: 'Entrevista',
    entries: state.facts,
    contacts: state.contacts,
    preferences: state.preferences,
    currentPreferences,
    contactNotes,
    generationConstraints,
    ai_used: state.exchanges.some(turn => turn.used_ai),
  }, {currentEntries: entries, currentContacts, onApply: async review => {
    applyReviewedProfile(review);
    applyInterviewPreferences(review.preferences);
    await save();
    await done();
    message('Revisão do perfil salva neste computador.');
  }});
}

function chipAction(id, remove) {
  const input = $(id);
  const draft = $(id + '-new');
  const list = split(input.value);
  const additions = remove ? [] : split(draft.value);
  if (!remove && !additions.length) return;
  const confirmation = input.closest('.assistant-fact')?.querySelector('[id$="-confirmed"]');
  if (confirmation) confirmation.checked = false;
  const updated = remove ? list.filter(value => value !== remove) : [...new Set([...list, ...additions])];
  input.value = updated.join(', ');
  if (!remove) draft.value = '';
  $(id + '-chips').innerHTML = updated.map(value => `<span class="assistant-chip">${esc(value)}<button type="button" data-chip-remove="${id}" data-value="${esc(value)}" aria-label="Remover ${esc(value)}">×</button></span>`).join('');
  markDirty(input.closest('[data-assistant-page]')?.dataset.assistantPage || activePage);
  if (boardPrefs.some(([key]) => id === 'pref-' + key)) showSources();
}

function commitChipInputs(area) {
  area.querySelectorAll('[data-chip-input]').forEach(input => {
    if (input.value.trim()) chipAction(input.dataset.chipInput);
  });
}

function initEvents() {
  bindMobility(()=>{markDirty('preferences');showCities();});
  bindJobSources({
    run: action, beforeRequest: save,
    onImported: async result => {
      await refresh();
      showSearchResults(result, {imported: true});
      message(`${result.job_ids.length} ${result.job_ids.length === 1 ? 'vaga importada' : 'vagas importadas'}.`);
    },
    onVariants: values => {
      const input = $('pref-search_variants-new');
      input.value = [input.value, ...values].filter(Boolean).join(', ');
      chipAction('pref-search_variants');
    },
  });
  $('screen-assistant').addEventListener('input',e=>{
    if (e.target.closest('#assistant-interview, #pasted-job, #assistant-ai, #assistant-chatgpt, #job-sources-settings, #job-import-options, #job-variant-review')
        || [...jobFilters, 'assistant-web-consent', 'pasted-history'].includes(e.target.id)) return;
    const page=e.target.closest('[data-assistant-page]')?.dataset.assistantPage;
    if(page)markDirty(page);
    const fact = e.target.closest('#assistant-facts .assistant-fact');
    const confirmation = fact?.querySelector('[id$="-confirmed"]');
    if (confirmation && e.target !== confirmation) confirmation.checked = false;
  });
  $('screen-assistant').addEventListener('change',e=>{
    if (e.target.closest('#assistant-ai')) markDirty('settings');
    if(e.target.closest('#assistant-work-modes'))showCities();
    if(e.target.id.endsWith('-category')&&e.target.id.startsWith('fact-')){collectEntries();showFacts();markDirty('profile');}
  });
  $('screen-assistant').addEventListener('click',e=>{
    const add=e.target.closest('[data-chip-add]'),remove=e.target.closest('[data-chip-remove]');
    if(add)chipAction(add.dataset.chipAdd);
    if(remove)chipAction(remove.dataset.chipRemove,remove.dataset.value);
  });
  $('screen-assistant').addEventListener('keydown',e=>{if(e.key==='Enter'&&e.target.dataset.chipInput){e.preventDefault();chipAction(e.target.dataset.chipInput);}});
  $('assistant-add-fact').onclick = () => {
    collectEntries();
    entries.push({id: crypto.randomUUID(), category: $('assistant-new-category').value, text: '', source: 'manual', confirmed: false});
    showFacts();
    markDirty('profile');
    $('assistant-facts').lastElementChild.querySelector('.assistant-grid input:not([type="hidden"])').focus();
  };
  $('assistant-add-disclosure').onclick = () => {
    collectProfileRules();
    generationConstraints.push({id: crypto.randomUUID(), scope: 'Divulgação', text: ''});
    showImportMetadata();
    markDirty('profile');
    $('assistant-profile-constraints').querySelector('div:last-child textarea').focus();
  };
  $('assistant-profile-constraints').onclick = event => {
    const button = event.target.closest('[data-remove-profile-rule]');
    if (!button) return;
    collectProfileRules();
    generationConstraints.splice(Number(button.dataset.removeProfileRule), 1);
    showImportMetadata();
    markDirty('profile');
    $('assistant-add-disclosure').focus();
  };
  $('assistant-confirm-all').onclick=()=>{collectEntries();entries.forEach(e=>e.confirmed=true);showFacts();markDirty('profile');message('Informações marcadas como confirmadas.');};
  $('assistant-add-city').onclick=()=>{
    const name=$('city-name').value.trim(),state=$('city-state').value.trim(),country=$('city-country').value.trim();
    if(!name){message('Informe a cidade de comparecimento.',true);return;}
    const city=[name,state,country].filter(Boolean).join(', ');if(!cities.includes(city))cities.push(city);
    $('city-name').value='';$('city-state').value='';showCities();markDirty('preferences');
  };
  $('assistant-cities').onclick=e=>{const b=e.target.closest('[data-remove-city]');if(b){cities.splice(Number(b.dataset.removeCity),1);showCities();markDirty('preferences');}};
  $('assistant-add-source').onclick=()=>{
    try {
      const url=new URL($('source-url').value),parts=url.pathname.split('/').filter(Boolean);
      if(url.protocol!=='https:'||url.username||url.password||url.port)throw new Error();
      let source,board;
      if(['boards.greenhouse.io','job-boards.greenhouse.io'].includes(url.hostname)){source='greenhouse_boards';board=parts[0];}
      if(url.hostname==='jobs.lever.co'){source='lever_boards';board=parts[0];}
      if(!source||!board||!/^[-\w]{1,80}$/.test(board))throw new Error();
      sourceNames[`${source}:${board}`]=$('source-name').value.trim()||board;$('source-name').value='';
      const el=$(`pref-${source}-new`);el.value=board;chipAction(`pref-${source}`);$('source-url').value='';
      message('Página adicionada às fontes.');
    } catch {message('Use uma página HTTPS de empresa em jobs.lever.co, boards.greenhouse.io ou job-boards.greenhouse.io.',true);}
  };
  $('assistant-retry-save').onclick = () => save().catch(() => {});
  $('job-navigation').onclick = event => {
    const view = event.target.closest('[data-job-view]')?.dataset.jobView;
    if (view) showJobsView(view);
  };
  $('assistant-refresh').onclick = () => action(async () => {
    await Promise.all([refresh(), pastedJobs.refresh()]);
    message('Histórico atualizado.');
  });
  $('assistant-search-all').onclick = () => action(async () => {
    await save();
    message('Consultando fontes de vagas e verificando os resultados…');
    const result = await task('/api/assistant/search-all');
    await refresh();
    showSearchResults(result);
    message(`Busca concluída. ${result.job_ids.length} ${result.job_ids.length === 1 ? 'vaga no resultado' : 'vagas no resultado'}.`);
  });
  $('assistant-web-search').onclick = () => action(async () => {
    await save();
    if (!config.llm.web_search_available || !config.ai_consent.web_search) {
      $('assistant-web-settings').focus();
      throw new Error($('assistant-web-availability').textContent);
    }
    message('Buscando vagas na web e conferindo fontes disponíveis…');
    const result = await task('/api/assistant/search-web');
    await refresh();
    showSearchResults(result);
    message([`Busca concluída. ${result.job_ids.length} vagas no resultado.`, ...result.errors].join('\n'));
  });
  $('assistant-search').onclick=()=>action(async()=>{await save();message('Pesquisando APIs públicas e verificando até cinco links…');const r=await task('/api/assistant/search');await refresh();showSearchResults(r);message(`Busca concluída: ${r.received} registros recebidos, ${r.job_ids.length} vagas neste resultado.\n${r.errors.join('\n')}`);});
  $('assistant-ai-test').onclick=()=>action(async()=>{
    await save();
    const draft=readAI('ai');
    const capabilities = $('chatgpt-capabilities');
    capabilities.hidden = true;
    $('assistant-test-details').hidden = true;
    $('assistant-test-status').textContent = draft.provider === 'chatgpt'
      ? 'Testando a conexão, a busca na web e a geração estruturada sem dados pessoais…'
      : 'Testando geração sem dados pessoais (até 60 segundos)…';
    try {
      const r = await testAI(draft);
      if (JSON.stringify(draft) !== JSON.stringify(readAI('ai'))) {
        throw new Error('O teste terminou para a configuração anterior. Teste novamente após concluir a edição.');
      }
      $('assistant-test-status').textContent = `${r.message} Modelo ${r.model}.`;
      $('assistant-test-details').hidden = false;
      $('assistant-test-metadata').textContent = `${r.provider} · ${r.protocol} · ${r.endpoint}`;
      if (r.capabilities) {
        capabilities.replaceChildren(...Object.entries({
          web_search: 'Busca na web', structured_output: 'Saída com JSON Schema',
        }).map(([key, label]) => {
          const available = r.capabilities[key];
          const result = available === true ? 'disponível' : available === false ? 'indisponível' : 'inconclusiva';
          const description = r.capability_details?.[key];
          const item = document.createElement('li');
          item.textContent = `${label} · ${result}.${description ? ' ' + description : ''}`;
          return item;
        }));
        capabilities.hidden = false;
      }
    } catch(e){$('assistant-test-status').textContent=e.message;
      if(e.diagnostic){$('assistant-test-details').hidden=false;$('assistant-test-metadata').textContent=Object.entries({...e.context,...e.diagnostic}).filter(([,v])=>v!==null&&v!==undefined&&v!=='').map(([k,v])=>`${k}: ${v}`).join(' · ');}
      throw e;
    }
  });
  $('assistant-remove-key').onclick=()=>action(async()=>{
    await save();
    const r=await apiFetch('/api/ai/credential',{method:'DELETE'});$('ai-api_key').value='';config.llm=r.llm;
    setAIStatus(r.llm?.available);
    renderInterview?.();
    $('assistant-key-status').textContent=credentialStatus(r.llm);$('assistant-test-status').textContent='Chave removida do cofre. Variáveis de ambiente são gerenciadas fora do aplicativo.';
  });
  [...jobFilters, 'assistant-min-score'].forEach(id => $(id).oninput = renderJobs);
  $('assistant-facts').onclick=e=>{if(e.target.closest('[data-add-activity], [data-remove-activity]')){collectEntries();const index=changeActivity(e.target,entries);entries[index].confirmed=false;showFacts();$('assistant-facts').children[index].open=true;markDirty('profile');return;}const b=e.target.closest('[data-remove-fact]');if(b){collectEntries();entries.splice(Number(b.dataset.removeFact),1);showFacts();markDirty('profile');}};
  $('assistant-import').onchange=()=>action(async()=>{
    const file=$('assistant-import').files[0];if(!file)return;
    collectEntries();const mode=$('assistant-import-mode').value;
    if(mode==='ai'&&!$('assistant-import-ai').checked){$('assistant-import').value='';throw new Error('Autorize o uso da IA ou selecione extração local.');}
    const form=new FormData();form.append('file',file);form.append('mode',mode);form.append('consent_ai',$('assistant-import-ai').checked?'true':'false');
    message(mode==='basic'?'Extraindo texto básico; nenhum campo será preenchido automaticamente…':'Extraindo campos para revisão…');
    try {
      const result=await apiFetch('/api/assistant/import',{method:'POST',body:form});
      if(result.mode==='basic'){
        $('assistant-import-suggestions').innerHTML=`<p>Importação básica de texto: sem extração estruturada. Nada foi aplicado ao perfil.</p><details open><summary>Texto extraído para consulta manual</summary><pre style="white-space:pre-wrap;max-height:300px;overflow:auto">${esc(result.text)}</pre></details>`;
        message('Texto básico extraído. Para preencher campos, escolha extração estruturada local ou importação inteligente com IA.');return;
      }
      $('assistant-import-suggestions').textContent='';
      openImportReview(result,{currentEntries:entries,currentContacts:read('contact',contacts),onApply:review=>{
        applyReviewedProfile(review);
        message(`Importação revisada aplicada aos campos. ${review.duplicate_count} duplicatas ignoradas. Itens não confirmados permanecem rascunhos.`);
      }});
      message('Revise os contatos e as categorias na janela de importação. Nada foi aplicado ainda.');
    } finally {$('assistant-import').value='';}
  });
  $('assistant-import-mode').onchange=()=>{
    const mode=$('assistant-import-mode').value;
    $('assistant-import-consent').hidden=mode!=='ai';
    $('assistant-import-mode-help').textContent = {
      basic: 'Mostra o texto para consulta manual.',
      ai: 'A IA complementa a leitura local. Revise o resultado antes de aplicar.',
      structured: 'Revise os campos extraídos no computador antes de aplicá-los.',
    }[mode];
  };
  $('assistant-kb').onclick=()=>action(async()=>{collectEntries();const r=await apiFetch('/api/assistant/kb-suggestions');const ids=new Set(entries.map(e=>e.id));entries.push(...r.entries.filter(e=>!ids.has(e.id)));showFacts();markDirty('profile');message('Sugestões do perfil antigo adicionadas para revisão. Confira a origem antes de confirmar.');});
  $('assistant-jobs').onclick=e=>action(async()=>{
    const b=e.target.closest('button');if(!b)return;
    if (b.hasAttribute('data-new-search')) showJobsView('search');
    else if (b.dataset.analyzeFound) {
      pastedJobs.openDiscoveredJob(jobs.find(job => job.id === Number(b.dataset.analyzeFound)));
    }
    else if(b.dataset.verify){message('Verificando link e correspondência da vaga…');const r=await task(`/api/assistant/jobs/${b.dataset.verify}/verify`);await refresh();message(r.message);}
    else if(b.dataset.download)await download(b.dataset.download,b.dataset.format);
    else if(b.dataset.preview)await download(b.dataset.preview,'pdf',true);
  });
  $('assistant-jobs').onchange=e=>{const s=e.target.closest('[data-job-status]');if(s)action(async()=>{await apiFetch(`/api/assistant/jobs/${s.dataset.jobStatus}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({status:s.value})});await refresh();message('Estado registrado no histórico.');});};
  $('assistant-close-preview').onclick=()=>{$('assistant-preview').close();$('assistant-pdf-frame').src='about:blank';if(previewUrl)URL.revokeObjectURL(previewUrl);};
  window.addEventListener('beforeunload',e=>{if(dirty.size){e.preventDefault();e.returnValue='';}});
}

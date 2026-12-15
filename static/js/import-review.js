import { escHtml as esc } from './api.js';
import { interviewReviewFields, collectInterviewPreferences, savedProfileSummary } from './interview-review.js';
import { activityEditor, collectActivities, changeActivity, proposeUpdates } from './activities.js';

const categories = {
  experience: 'Experiências', education: 'Formação', project: 'Projetos', skill: 'Competências',
  language: 'Idiomas', certification: 'Certificações', research: 'Pesquisa', other: 'Outras informações',
};
const icons = {
  experience: 'briefcase-business', education: 'graduation-cap', project: 'folder-open', skill: 'shapes',
  language: 'languages', certification: 'award', research: 'book-open', other: 'file-text',
};
const contactLabels = {
  first_name: 'Nome', last_name: 'Sobrenome', email: 'E-mail', phone_country_code: 'Código do país',
  phone: 'Telefone', city: 'Cidade', state: 'Estado', country: 'País', github_url: 'GitHub',
  linkedin_url: 'LinkedIn', portfolio_url: 'Portfólio',
};

function comparisonSide(label, entry) {
  const activities = entry.activities || [];
  const fields = [
    ['Empresa', entry.organization], ['Cargo', entry.title], ['Início', entry.start_date],
    ['Fim', entry.end_date], ['Descrição', entry.text], ['Datas', entry.date_notes?.join(' · ')],
    ['Status', entry.confirmed ? 'Confirmado' : 'Rascunho'], ['ID', entry.id],
  ];
  return `<div>
    <strong>${label} · ${activities.length} ${activities.length === 1 ? 'atividade' : 'atividades'}</strong>
    ${activities.map(activity => {
      const dates = [activity.start_date, activity.end_date].filter(Boolean).join(' — ');
      return `<details><summary>${esc(activity.title)}</summary>
        <small>${esc(dates)}</small><p>${esc(activity.text)}</p><small>${esc(activity.technologies?.join(', '))}</small>
      </details>`;
    }).join('')}
    <details><summary>Dados do vínculo</summary><dl>
      ${fields.filter(([, value]) => value).map(([name, value]) => `<div><dt>${name}</dt><dd>${esc(value)}</dd></div>`).join('')}
    </dl></details>
  </div>`;
}

function recordHeading(entry) {
  const title = entry.title || entry.organization || entry.text?.slice(0, 75) || categories[entry.category];
  const dates = [entry.start_date, entry.end_date].filter(Boolean).join(' — ');
  const context = [entry.organization !== title && entry.organization, dates].filter(Boolean).join(' · ');
  return `<span>${esc(title)}${context ? `<small>${esc(context)}</small>` : ''}</span>`;
}

function factEditor(entry, index, before, included, confirmed, expanded) {
  const category = entry.category;
  const notes = [...(entry.date_notes || []), ...(entry.uncertainties || [])];
  const input = (key, label, value = entry[key]) => `<label>${label}
    <input data-import-index="${index}" data-import-field="${key}" value="${esc(value)}">
  </label>`;
  const action = before ? 'Atualizar vínculo' : 'Incluir no perfil';
  return `<article class="review-record" data-review-category="${category}">
    <input type="checkbox" data-include-fact="${esc(entry.id)}" ${included ? 'checked' : ''}
      aria-label="${action}" aria-describedby="review-title-${index}" title="${action}">
    <details data-review-id="${esc(entry.id)}" ${expanded ? 'open' : ''}>
      <summary id="review-title-${index}">${recordHeading(entry)}</summary>
      <div class="review-editor">
        ${before ? `<details class="review-disclosure" open data-update-diff>
          <summary><i data-icon="columns-2"></i>Comparar atualização</summary>
          <p>Marque este vínculo para atualizá-lo e confirme os dados revisados.</p>
          <div class="review-comparison">${comparisonSide('Atual', before)}${comparisonSide('Proposta', entry)}</div>
        </details>` : ''}
        <div class="assistant-grid">
          <label>Categoria<select data-import-index="${index}" data-import-field="category">
            ${Object.entries(categories).map(([key, label]) => `<option value="${key}" ${key === category ? 'selected' : ''}>${label}</option>`).join('')}
          </select></label>
          ${input('title', category === 'language' ? 'Idioma' : category === 'experience' ? 'Cargo' : 'Título')}
          ${['experience', 'education', 'research'].includes(category) ? input('organization', category === 'experience' ? 'Empresa' : 'Instituição') : ''}
          ${['experience', 'education', 'project', 'research'].includes(category) ? input('start_date', 'Início') + input('end_date', 'Fim ou previsão') : ''}
          ${category === 'language' ? input('proficiency', 'Nível') + input('proficiency_basis', 'Origem da avaliação') : ''}
          ${entry.technologies?.length ? input('technologies', 'Competências', entry.technologies.join(', ')) : ''}
          ${entry.url ? input('url', 'Link') : ''}
          <label class="import-wide">Descrição<textarea rows="3" data-import-index="${index}" data-import-field="text">${esc(entry.text)}</textarea></label>
        </div>
        ${notes.length ? `<p>${esc(notes.join(' · '))}</p>` : ''}
        ${category === 'experience' ? activityEditor(entry.activities || [], index, entry.organization) : ''}
        ${entry.source_excerpt ? `<details class="review-disclosure"><summary><i data-icon="quote"></i>Trecho original</summary><pre>${esc(entry.source_excerpt)}</pre></details>` : ''}
        <label class="review-confirm"><input type="checkbox" data-confirm-fact="${esc(entry.id)}" ${confirmed ? 'checked' : ''}>Revisei e confirmo estes dados</label>
      </div>
    </details>
    <button type="button" class="btn btn-ghost" data-delete-import="${index}" aria-label="Excluir da revisão"
      aria-describedby="review-title-${index}" title="Excluir da revisão"><i data-icon="trash-2"></i></button>
  </article>`;
}

export function openImportReview(result, {currentEntries, currentContacts, onApply}) {
  const dialog = document.getElementById('assistant-import-review');
  const reconciled = proposeUpdates([
    ...(result.entries || []),
    ...(result.updates || []).map(update => update.incoming),
  ], currentEntries);
  const updates = new Map(reconciled.updates.map(update => [update.proposed.id, update]));
  const proposed = [...reconciled.entries, ...reconciled.updates.map(update => update.proposed)];
  const known = new Set(currentEntries.map(entry => entry.import_key || entry.id));
  const initial = proposed.length;
  const facts = structuredClone(proposed.filter(entry => updates.has(entry.id) || !known.has(entry.import_key || entry.id)));
  const removedDuplicates = (result.duplicate_count || 0) + reconciled.duplicates + initial - facts.length;
  const contactValues = {...(result.contacts || {})};
  const contactFields = Object.keys(contactLabels).filter(key => key in contactValues);
  const excludedContacts = new Set(contactFields.filter(key => currentContacts[key] && currentContacts[key] !== contactValues[key]));
  const included = new Set(facts.filter(entry => !updates.has(entry.id)).map(entry => entry.id));
  const confirmed = new Set();
  const expanded = new Set([facts[0]?.id, ...updates.keys()]);
  const legacy = currentEntries.filter(entry => entry.source === result.source && !entry.import_key && !entry.confirmed);
  const el = id => document.getElementById(id);
  const interview = result.mode === 'interview';
  el('assistant-import-review-title').textContent = interview ? 'Revisar entrevista' : 'Revisar importação';
  el('assistant-interview-saved').innerHTML = interview
    ? savedProfileSummary(result, currentContacts, currentEntries, contactLabels, categories)
    : '';
  el('assistant-interview-preferences').innerHTML = interview ? interviewReviewFields(result) : '';
  el('assistant-import-contact-section').hidden = !contactFields.length && !result.contact_notes?.length;
  el('assistant-import-review-contacts').innerHTML = contactFields.map(key => {
    const changed = excludedContacts.has(key);
    return `<div class="review-field">
      <label><input type="checkbox" data-include-contact="${key}" ${changed ? '' : 'checked'}>${contactLabels[key]}</label>
      <input aria-label="${contactLabels[key]}" data-import-contact="${key}" value="${esc(contactValues[key])}">
      ${changed ? `<small class="review-previous">Atual · ${esc(currentContacts[key])}</small>` : ''}
    </div>`;
  }).join('');
  el('assistant-import-contact-notes').textContent = (result.contact_notes || []).join('\n');
  const constraints = el('assistant-import-review-constraints');
  constraints.parentElement.hidden = !result.constraints?.length;
  constraints.parentElement.open = false;
  constraints.innerHTML = (result.constraints || []).map(rule =>
    `<li><strong>${esc(rule.scope || 'Perfil')}</strong> · ${esc(rule.text)}</li>`).join('');
  const warning = el('assistant-import-review-warnings');
  warning.textContent = (result.warnings || []).join('\n');

  function collect() {
    expanded.clear();
    dialog.querySelectorAll('[data-review-id][open]').forEach(node => expanded.add(node.dataset.reviewId));
    dialog.querySelectorAll('[data-import-field]').forEach(node => {
      const entry = facts[Number(node.dataset.importIndex)];
      const key = node.dataset.importField;
      entry[key] = key === 'technologies' ? node.value.split(',').map(value => value.trim()).filter(Boolean) : node.value;
    });
    dialog.querySelectorAll('[data-import-contact]').forEach(node => {
      contactValues[node.dataset.importContact] = node.value;
    });
    excludedContacts.clear();
    included.clear();
    confirmed.clear();
    dialog.querySelectorAll('[data-include-contact]:not(:checked)').forEach(node => excludedContacts.add(node.dataset.includeContact));
    dialog.querySelectorAll('[data-include-fact]:checked').forEach(node => included.add(node.dataset.includeFact));
    dialog.querySelectorAll('[data-confirm-fact]:checked').forEach(node => confirmed.add(node.dataset.confirmFact));
    collectActivities(dialog, facts);
  }
  function render() {
    const counts = [];
    if (facts.length) counts.push(`${facts.length} ${facts.length === 1 ? 'item' : 'itens'}`);
    if (contactFields.length) counts.push(`${contactFields.length} ${contactFields.length === 1 ? 'campo de contato' : 'campos de contato'}`);
    if (removedDuplicates) counts.push(`${removedDuplicates} ${removedDuplicates === 1 ? 'duplicata ignorada' : 'duplicatas ignoradas'}`);
    counts.push(result.ai_used ? 'Com ajuda da IA' : 'Modo local');
    el('assistant-import-summary').textContent = counts.join(' · ');
    el('assistant-import-review-facts').innerHTML = Object.entries(categories).map(([category, label]) => {
      const group = facts.map((entry, index) => ({entry, index})).filter(({entry}) => entry.category === category);
      if (!group.length) return '';
      return `<section><h3><i data-icon="${icons[category]}"></i>${label}<span>${group.length}</span></h3>
        ${group.map(({entry, index}) => factEditor(entry, index, updates.get(entry.id)?.before,
          included.has(entry.id), confirmed.has(entry.id), expanded.has(entry.id))).join('')}
      </section>`;
    }).join('');
  }

  dialog.oninput = event => {
    if (!event.target.matches('[data-import-field], [data-activity-field]')) return;
    const confirmation = event.target.closest('[data-review-category]')?.querySelector('[data-confirm-fact]');
    if (confirmation) confirmation.checked = false;
  };
  dialog.onchange = event => {
    if (!event.target.matches('[data-import-field], [data-activity-field]')) return;
    const {importIndex, index, importField} = event.target.dataset;
    collect();
    if (importField === 'category') {
      render();
      dialog.querySelector(`[data-import-index="${importIndex}"][data-import-field="category"]`)?.focus();
      return;
    }
    const entry = facts[Number(importIndex ?? index)];
    const record = event.target.closest('[data-review-category]');
    record.querySelector('summary').innerHTML = recordHeading(entry);
    const proposal = record.querySelector('.review-comparison > :last-child');
    if (proposal) proposal.outerHTML = comparisonSide('Proposta', entry);
  };
  dialog.onclick = event => {
    const activity = event.target.closest('[data-add-activity], [data-remove-activity]');
    const remove = event.target.closest('[data-delete-import]');
    if (!activity && !remove) return;
    collect();
    if (activity) {
      const index = changeActivity(activity, facts);
      confirmed.delete(facts[index].id);
    } else {
      facts.splice(Number(remove.dataset.deleteImport), 1);
    }
    render();
  };
  el('assistant-import-apply').onclick = () => apply(false);
  el('assistant-import-confirm-apply').onclick = () => apply(true);
  el('assistant-import-cancel').onclick = () => dialog.close();
  el('assistant-import-legacy').innerHTML = legacy.length ? `<h3><i data-icon="files"></i>Rascunhos anteriores</h3>
    ${legacy.map(entry => `<label class="review-confirm"><input type="checkbox" data-replace-legacy="${esc(entry.id)}">
      Substituir ${esc(entry.title || entry.organization || categories[entry.category] || 'rascunho')}</label>
      <details class="review-disclosure"><summary>Texto anterior</summary><pre>${esc(entry.text)}</pre></details>`).join('')}` : '';
  let saving = false;
  dialog.oncancel = event => {
    if (saving) event.preventDefault();
  };
  async function apply(confirmAll) {
    if (saving) return;
    collect();
    const preferenceFields = el('assistant-interview-preferences');
    const fieldsToApply = [...preferenceFields.querySelectorAll('[data-review-value]')]
      .filter(input => input.closest('fieldset').querySelector('[data-review-include]').checked);
    if (interview && fieldsToApply.some(input => !input.reportValidity())) return;
    const preferences = interview ? collectInterviewPreferences(preferenceFields) : {};
    const selected = facts.filter(entry => included.has(entry.id))
      .map(entry => ({...entry, confirmed: confirmAll || confirmed.has(entry.id)}));
    const contacts = Object.fromEntries(Object.entries(contactValues).filter(([key]) => !excludedContacts.has(key)));
    const review = {
      preferences,
      entries: selected.filter(entry => !updates.has(entry.id)),
      updates: selected.filter(entry => updates.has(entry.id)),
      contacts,
      constraints: result.constraints || [],
      contact_notes: result.contact_notes || [],
      location_is_reference: result.location_is_reference,
      duplicate_count: removedDuplicates,
      replace_ids: [...dialog.querySelectorAll('[data-replace-legacy]:checked')].map(node => node.dataset.replaceLegacy),
    };
    const controls = [...dialog.querySelectorAll('button:enabled, input:enabled, select:enabled, textarea:enabled')];
    saving = true;
    controls.forEach(control => { control.disabled = true; });
    warning.textContent = 'Salvando revisão…';
    try {
      await onApply(review);
      dialog.close();
    } catch (error) {
      warning.textContent = error.message;
      warning.scrollIntoView({block: 'nearest'});
    } finally {
      saving = false;
      controls.forEach(control => { control.disabled = false; });
    }
  }
  render();
  dialog.showModal();
  dialog.querySelector('.review-content').scrollTop = 0;
}

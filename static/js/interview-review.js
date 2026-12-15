
import { escHtml as esc } from './api.js';

const labels = {
  job_titles: 'Cargos desejados',
  direct_locations: 'Cidades de trabalho presencial',
  work_modes: 'Modalidades de trabalho',
  contract_types: 'Tipos de contrato',
  salary_min: 'Salário mínimo mensal (R$)',
  citizenship_countries: 'Cidadanias',
  valid_passport_countries: 'Passaportes válidos',
  work_authorization_countries: 'Autorização de trabalho',
  sponsorship_countries: 'Países onde precisa de patrocínio',
};
const modes = {remote: 'Remoto', hybrid: 'Híbrido', 'on-site': 'Presencial'};
const separator = key => key === 'direct_locations' ? '; ' : ', ';
const display = (key, value) => Array.isArray(value)
  ? value.map(item => key === 'work_modes' ? modes[item] : item).join(separator(key))
  : (value ?? '');

function field(key, value, previous) {
  const changed = previous !== '' && previous !== display(key, value);
  let control;
  if (key === 'work_modes') {
    control = `<div class="review-modes">${Object.entries(modes).map(([mode, label]) => `
      <label><input type="checkbox" data-review-mode value="${mode}" ${value.includes(mode) ? 'checked' : ''}>${label}</label>
    `).join('')}</div>`;
  } else {
    const attributes = key === 'salary_min'
      ? ' type="number" min="1" max="10000000" step="1"'
      : key.endsWith('_countries') ? ' pattern="[\\p{L}\\s,.’\\x27\\x2D]*" title="Separe os países por vírgulas"' : '';
    const hint = key === 'direct_locations' ? '<small>Separe as cidades por ponto e vírgula.</small>' : '';
    control = `<input aria-label="${labels[key]}" data-review-value${attributes} value="${esc(display(key, value))}">${hint}`;
  }
  return `<fieldset class="review-field" data-review-preference="${key}">
    <legend><label><input type="checkbox" data-review-include ${changed ? '' : 'checked'}>${labels[key]}</label></legend>
    ${control}
    ${changed ? `<small class="review-previous">Atual · ${esc(previous)}</small>` : ''}
  </fieldset>`;
}

export function interviewReviewFields(result) {
  const preferences = Object.entries(result.preferences).filter(([key]) => Object.hasOwn(labels, key));
  if (!preferences.length) return '';
  return `<h3><i data-icon="sliders-horizontal"></i>Preferências</h3>
    <div class="assistant-grid">
      ${preferences.map(([key, value]) => field(key, value, display(key, result.currentPreferences[key]))).join('')}
    </div>`;
}
export function collectInterviewPreferences(container) {
  const selected = [];
  for (const group of container.querySelectorAll('[data-review-preference]')) {
    if (!group.querySelector('[data-review-include]').checked) continue;
    const key = group.dataset.reviewPreference;
    if (key === 'work_modes') {
      selected.push([key, [...group.querySelectorAll('[data-review-mode]:checked')].map(input => input.value)]);
      continue;
    }
    const value = group.querySelector('[data-review-value]').value.trim();
    selected.push([key, key === 'salary_min'
      ? (value === '' ? null : Number(value))
      : [...new Set(value.split(key === 'direct_locations' ? ';' : ',').map(item => item.trim()).filter(Boolean))]]);
  }
  return Object.fromEntries(selected);
}


function savedFields(fields) {
  return fields.map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('');
}

export function savedProfileSummary(result, contacts, entries, contactLabels, categories) {
  const contactList = savedFields(Object.entries(contacts)
    .filter(([, value]) => value?.length)
    .map(([key, value]) => [contactLabels[key] || 'Outros links profissionais', Array.isArray(value) ? value.join(', ') : value]));
  const preferenceList = savedFields(Object.entries(labels)
    .map(([key, label]) => [label, display(key, result.currentPreferences[key])])
    .filter(([, value]) => value !== ''));
  const trajectory = entries.map(entry => {
    const heading = [categories[entry.category], entry.title, entry.organization].filter(Boolean).join(' · ');
    const period = [entry.start_date, entry.end_date].filter(Boolean).join(' — ');
    const details = [entry.text, period, entry.proficiency, ...(entry.technologies || []), entry.location, entry.url].filter(Boolean);
    const activities = (entry.activities || []).map(activity => `<li>${esc(activity.title)} · ${esc(activity.text)}</li>`).join('');
    return `<li><strong>${esc(heading)}</strong>
      <small>${entry.confirmed ? 'Confirmada' : 'Rascunho'} · ${esc(entry.source || 'manual')}</small>
      <p>${esc(details.join(' · '))}</p>${activities ? `<ul>${activities}</ul>` : ''}</li>`;
  }).join('');
  const notes = [...result.contactNotes, ...result.generationConstraints.map(item => item.text)];
  if (!contactList && !trajectory && !preferenceList && !notes.length) return '';
  return `<details class="review-disclosure"><summary><i data-icon="history"></i>Dados já salvos</summary>
    ${contactList ? `<h4>Contato</h4><dl>${contactList}</dl>` : ''}
    ${trajectory ? `<h4>Trajetória</h4><ul>${trajectory}</ul>` : ''}
    ${preferenceList ? `<h4>Preferências</h4><dl>${preferenceList}</dl>` : ''}
    ${notes.length ? `<h4>Observações</h4><ul>${notes.map(note => `<li>${esc(note)}</li>`).join('')}</ul>` : ''}
  </details>`;
}

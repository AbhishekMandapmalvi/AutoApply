
import { escHtml as esc } from './api.js';

const labels = {
  job_titles: 'Cargos desejados',
  direct_locations: 'Cidades de comparecimento',
  work_modes: 'Modalidades de trabalho',
  contract_types: 'Tipos de contrato',
  salary_min: 'Salário mínimo mensal em reais',
  citizenship_countries: 'Cidadanias',
  valid_passport_countries: 'Países de passaportes válidos',
  work_authorization_countries: 'Países com autorização de trabalho',
  sponsorship_countries: 'Países onde precisa de patrocínio',
};
const modes = {remote: 'Remoto', hybrid: 'Híbrido', 'on-site': 'Presencial'};
const separator = key => key === 'direct_locations' ? '; ' : ', ';
const display = (key, value) => Array.isArray(value)
  ? value.map(item => key === 'work_modes' ? modes[item] : item).join(separator(key))
  : (value ?? '');

function field(key, value, previous) {
  const changed = previous !== '' && previous !== display(key, value);
  const included = changed ? '' : 'checked';
  let control;
  if (key === 'work_modes') {
    control = Object.entries(modes).map(([mode, label]) => `<label><input type="checkbox" data-review-mode value="${mode}" ${value.includes(mode) ? 'checked' : ''}> ${label}</label>`).join('');
  } else {
    const attributes = key === 'salary_min'
      ? ' type="number" min="1" max="10000000" step="1"'
      : key.endsWith('_countries') ? ' pattern="[\\p{L}\\s,.’\\x27\\x2D]*" title="Use apenas os nomes dos países separados por vírgulas"' : '';
    const hint = key === 'direct_locations' ? '<small>Separe as localidades por ponto e vírgula.</small>' : '';
    control = `<label>Resposta<input data-review-value${attributes} value="${esc(display(key, value))}">${hint}</label>`;
  }
  return `<fieldset data-review-preference="${key}"><legend>${labels[key]}</legend>
    ${changed ? `<p>Valor atual: ${esc(previous)}</p>` : ''}
    <label><input type="checkbox" data-review-include ${included}> Aplicar preferência</label>
    ${control}</fieldset>`;
}

export function interviewReviewFields(result) {
  const preferences = Object.entries(result.preferences).filter(([key]) => Object.hasOwn(labels, key));
  if (!preferences.length) return '';
  return '<h3>Preferências informadas na entrevista</h3><div class="assistant-grid">' +
    preferences.map(([key, value]) => field(key, value, display(key, result.currentPreferences[key]))).join('') +
    '</div>';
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


export function savedProfileSummary(result, contacts, entries, contactLabels, categories) {
  const values = Object.entries(contacts).filter(([, value]) => value?.length)
    .map(([key, value]) => [contactLabels[key] || 'Outros links profissionais', Array.isArray(value) ? value.join(', ') : value]);
  const contactList = values.map(([label, value]) => `<li>${esc(label)}: ${esc(value)}</li>`).join('');
  const preferenceList = Object.entries(labels)
    .map(([key, label]) => [label, display(key, result.currentPreferences[key])])
    .filter(([, value]) => value !== '')
    .map(([label, value]) => `<li>${esc(label)}: ${esc(value)}</li>`).join('');
  const trajectory = entries.map(entry => {
    const heading = [categories[entry.category], entry.title, entry.organization].filter(Boolean).join(' · ');
    const period = [entry.start_date, entry.end_date].filter(Boolean).join(' — ');
    const details = [entry.text, period, entry.proficiency, ...(entry.technologies || []), entry.location, entry.url].filter(Boolean);
    const activities = (entry.activities || []).map(activity => `<li>${esc(activity.title)} · ${esc(activity.text)}</li>`).join('');
    return `<li><strong>${esc(heading)}</strong> · ${entry.confirmed ? 'Confirmada' : 'Precisa de revisão'} · ${esc(entry.source || 'manual')}
      <p>${esc(details.join(' · '))}</p>${activities ? `<ul>${activities}</ul>` : ''}</li>`;
  }).join('');
  const notes = [...result.contactNotes, ...result.generationConstraints.map(item => item.text)];
  return `<details><summary>Informações que já estavam no perfil</summary>
    <p>Depois de aplicar esta revisão, você pode editar esses dados em Meu perfil e Preferências de vagas.</p>
    ${contactList ? `<h3>Contatos</h3><ul>${contactList}</ul>` : ''}
    ${trajectory ? `<h3>Trajetória</h3><ul>${trajectory}</ul>` : ''}
    ${preferenceList ? `<h3>Preferências</h3><ul>${preferenceList}</ul>` : ''}
    ${notes.length ? `<h3>Observações</h3><ul>${notes.map(note => `<li>${esc(note)}</li>`).join('')}</ul>` : ''}
  </details>`;
}

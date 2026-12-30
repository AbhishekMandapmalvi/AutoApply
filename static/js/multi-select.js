/* MULTI-SELECT - a button that opens a list of checkboxes (#214).
   The list stays where it is while it is open: new counts are written into it, and it is
   put in order (chosen first) the next time it opens, so nothing moves under the owner. */
import { t } from './i18n.js';

const SEARCH_FROM = 10;              // longer lists get a search box

function el(tag, className, parent) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (parent) parent.appendChild(node);
  return node;
}

const fold = text => text.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

/** `labelId` names the element that labels the control. onChange gets the chosen values. */
export function createMultiSelect({ id, labelId, onChange }) {
  const node = el('div', 'multi-select');
  const button = el('button', 'form-control multi-select-button', node);
  button.type = 'button';
  button.id = id;
  button.setAttribute('aria-labelledby', `${labelId} ${id}`);
  button.setAttribute('aria-expanded', 'false');
  button.setAttribute('aria-controls', `${id}-list`);
  const panel = el('div', 'multi-select-panel hidden', node);
  panel.id = `${id}-list`;
  panel.setAttribute('role', 'group');
  panel.setAttribute('aria-labelledby', labelId);
  const search = el('input', 'form-control multi-select-search hidden', panel);
  search.type = 'search';
  search.autocomplete = 'off';
  const list = el('div', 'multi-select-list', panel);
  const none = el('p', 'form-hint hidden', panel);

  let items = [];                    // [{ value, label, count }]
  let chosen = [];
  const rows = new Map();            // value -> { row, box, name, count }
  const isOpen = () => !panel.classList.contains('hidden');

  function addRow(item) {
    const row = el('label', 'multi-select-row', list);
    const box = el('input', '', row);
    box.type = 'checkbox';
    box.value = item.value;
    const entry = { row, box, name: el('span', '', row), count: el('span', 'multi-select-count', row) };
    box.addEventListener('change', () => {
      chosen = box.checked ? [...chosen, item.value] : chosen.filter(v => v !== item.value);
      caption();
      onChange([...chosen]);
    });
    rows.set(item.value, entry);
    return entry;
  }

  // A chosen value stays listed although nothing has it any more.
  function all() {
    const known = new Set(items.map(i => i.value));
    return [...items, ...chosen.filter(v => !known.has(v)).map(v => ({ value: v, label: labelOf(v), count: 0 }))];
  }

  const labels = new Map();
  const labelOf = value => labels.get(value) || value;

  function draw() {
    let entries = all();
    if (!isOpen()) {
      list.textContent = '';
      rows.clear();
      const first = i => (chosen.includes(i.value) ? 0 : 1);
      entries = entries.map((item, at) => ({ item, at }))
        .sort((a, b) => first(a.item) - first(b.item) || a.at - b.at).map(e => e.item);
    }
    const counts = new Map(entries.map(i => [i.value, i.count]));
    entries.forEach(item => { if (!rows.has(item.value)) addRow(item); });
    rows.forEach((entry, value) => {
      const count = counts.get(value) || 0;
      entry.name.textContent = labelOf(value);
      entry.count.textContent = `(${count})`;
      entry.box.checked = chosen.includes(value);
    });
    search.classList.toggle('hidden', rows.size < SEARCH_FROM);
    narrow();
    caption();
  }

  function caption() {
    const names = chosen.map(labelOf);
    button.textContent = !names.length ? t('postings-filters.any')
      : names.length <= 2 ? names.join(' · ')
        : t('postings-filters.chosen', { first: names[0], more: names.length - 1 });
    button.title = names.join(' · ');
    button.classList.toggle('multi-select-set', names.length > 0);
  }

  function narrow() {
    const wanted = fold(search.classList.contains('hidden') ? '' : search.value.trim());
    let shown = 0;
    rows.forEach((entry, value) => {
      const fits = fold(labelOf(value)).includes(wanted);
      entry.row.classList.toggle('hidden', !fits);
      if (fits) shown += 1;
    });
    none.textContent = t('postings-filters.no_choice');
    none.classList.toggle('hidden', shown > 0);
  }

  function open() {
    if (isOpen() || button.disabled) return;
    search.value = '';
    search.placeholder = t('postings-filters.search');
    search.setAttribute('aria-label', t('postings-filters.search'));
    draw();
    panel.classList.remove('hidden');
    button.setAttribute('aria-expanded', 'true');
    list.scrollTop = 0;
  }

  function close(focus = false) {
    if (!isOpen()) return;
    panel.classList.add('hidden');
    button.setAttribute('aria-expanded', 'false');
    if (focus) button.focus();
  }

  function step(by) {
    const stops = [...panel.querySelectorAll('input')].filter(n => n.offsetParent !== null);
    const at = stops.indexOf(document.activeElement);
    stops[Math.max(0, Math.min(stops.length - 1, at + by))]?.focus();
  }

  button.addEventListener('click', () => (isOpen() ? close() : open()));
  search.addEventListener('input', narrow);
  node.addEventListener('keydown', e => {
    if (e.key === 'Escape' && isOpen()) {
      e.preventDefault();
      e.stopPropagation();
      close(true);
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      open();
      step(e.key === 'ArrowDown' ? 1 : -1);
    }
  });
  node.addEventListener('focusout', e => {
    // No relatedTarget: a click on the page, which the listener below handles.
    if (e.relatedTarget && !node.contains(e.relatedTarget)) close();
  });
  document.addEventListener('pointerdown', e => { if (!node.contains(e.target)) close(); });

  return {
    node,
    button,
    setItems(next) {
      items = next;
      next.forEach(i => labels.set(i.value, i.label));
      draw();
    },
    /** Name every known value again, and these ones; shown by the next setChosen. */
    rename(name, values) {
      [...labels.keys(), ...values].forEach(value => labels.set(value, name(value)));
    },
    setChosen(next) {
      chosen = [...next];
      draw();
    },
    setDisabled(off) {
      if (off) close();
      button.disabled = off;
    },
  };
}

/* What is particular to an Ashby form; form.js does the rest. The markup was read from
   Ashby's own page script (#258). The page saves each entry to Ashby as it is made. The
   "Autofill from resume" box above the form is never used. */
const site = (() => {
  const FORM = '.ashby-application-form-container';
  const TITLE = '.ashby-application-form-question-title';
  const tidy = text => text.replace(/\s+/g, ' ').trim();
  const sleep = ms => new Promise(done => setTimeout(done, ms));
  const find = field => document.querySelector(field.selector);
  const inside = (entry, selector) => tidy(entry.querySelector(selector)?.textContent || '');

  function read(entry) {
    const title = entry.querySelector(TITLE);
    const here = `[data-field-entry-id="${CSS.escape(entry.dataset.fieldEntryId || '')}"]`;
    const survey = !!entry.closest('.ashby-survey-form-container');
    const field = {
      id: entry.dataset.fieldPath, kind: 'unsupported', type: '', label: inside(entry, TITLE),
      description: inside(entry, '.ashby-application-form-question-description'),
      required: !!title && (/required/i.test(title.className)
        || getComputedStyle(title, '::after').content.includes('*')),
      demographic: survey || entry.dataset.fieldPath.startsWith('_systemfield_eeoc'),
      options: [], selector: here,
    };
    const labelled = kind => [...entry.querySelectorAll(`input[type="${kind}"]`)].map(input => ({
      label: tidy(entry.querySelector(`label[for="${CSS.escape(input.id)}"]`)?.textContent || ''),
      selector: `${here} [id="${CSS.escape(input.id)}"]`,
    }));
    const inputs = [...entry.querySelectorAll('input, textarea, select')];
    const only = inputs.length === 1 ? inputs[0] : null;
    if (entry.querySelector('.ashby-application-form-input-yesno')) {
      field.kind = 'select';
      field.options = [...entry.querySelectorAll('button[type="button"][data-option]')].map(b => ({
        label: tidy(b.textContent), selector: `${here} button[data-option="${b.dataset.option}"]` }));
    } else if (entry.querySelector('.ashby-application-form-input-radio-group')) {
      field.kind = 'select';
      field.options = labelled('radio');
    } else if (entry.querySelector('.ashby-application-form-input-checkbox-group')) {
      field.kind = 'checkbox_group';
      field.options = labelled('checkbox');
      if (field.options.length === 1) {          // what is agreed to may stand above it
        const section = entry.closest('.ashby-application-form-section-container');
        field.description = [field.description, section
          ? inside(section, '.ashby-application-form-section-header-description') : '']
          .filter(Boolean).join('\n');
      }
    } else if (only && only.getAttribute('role') === 'combobox') {
      field.kind = 'select';
      field.selector = `${here} input`;
      field.type = only.closest('fieldset') ? 'list' : 'place';
    } else if (only && only.tagName === 'TEXTAREA') {
      Object.assign(field, { kind: 'long_text', selector: `${here} textarea` });
    } else if (only && only.type === 'file') {
      Object.assign(field, { kind: 'file', selector: `${here} input` });
    } else if (only && ['text', 'email', 'tel', 'url', 'number'].includes(only.type)
        && !only.closest('.react-datepicker-wrapper')) {
      Object.assign(field, { kind: 'text', type: only.type, selector: `${here} input` });
    }
    return field;
  }

  const popup = field => {
    const list = document.getElementById(find(field).getAttribute('aria-controls') || '');
    return list ? [...list.querySelectorAll('[role="option"]')] : [];
  };

  /** The arrow beside a list. It is no submit button: that would send the form. */
  function toggle(field, open) {
    const input = find(field);
    const arrow = document.querySelector(field.selector.replace(/ input$/, ' button[type="button"]'));
    if (arrow && (input.getAttribute('aria-expanded') === 'true') !== open) arrow.click();
  }

  async function openList(field) {
    toggle(field, true);
    for (const end = Date.now() + 1500; Date.now() < end && !popup(field).length;) await sleep(50);
    return popup(field);
  }

  return {
    patience: 10000,                             // the page's script builds the form
    form: () => document.querySelector(FORM),
    scan: () => {
      const seen = new Set();
      return [...document.querySelectorAll(`${FORM} [data-field-path]`)]
        .filter(entry => entry.checkVisibility()).map(read)
        .filter(field => !seen.has(field.id) && seen.add(field.id));
    },
    async complete(field) {
      if (field.type !== 'list') return;
      field.options = (await openList(field)).map(n => ({ label: tidy(n.innerText) }));
      toggle(field, false);
    },
    async choose(field, [label]) {
      if (field.type === 'list') {
        const option = (await openList(field)).find(n => tidy(n.innerText) === label);
        if (option) option.click();
        await sleep(50);
        toggle(field, false);
        return;
      }
      const control = document.querySelector(field.options.find(o => o.label === label).selector);
      // A second press on Yes or No would take the answer back.
      if (control.getAttribute('aria-pressed') !== 'true' && !control.checked) control.click();
    },
    selected(field) {
      if (field.type) return [find(field).value.trim()].filter(Boolean);
      return field.options.filter(o => {
        const control = document.querySelector(o.selector);
        return control.getAttribute('aria-pressed') === 'true' || control.checked === true;
      }).map(o => o.label);
    },
    openPlaces() {},
    places: popup,
    closePlaces: field => toggle(field, false),
    typed(input) {                               // saved when the field is left
      input.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
    },
    async attached(field) {                      // sending the file takes a moment
      const busy = () => document.querySelector(`${field.selector.replace(/ input$/, '')} [role="progressbar"]`);
      await sleep(300);
      for (const end = Date.now() + 30000; Date.now() < end && busy();) await sleep(200);
    },
    holdsFile: (field, name) => [...document.querySelectorAll(
      `${field.selector.replace(/ input$/, '')} .ashby-application-form-input-file-item-name`)]
      .some(n => n.textContent.includes(name)),
    settle: () => sleep(800),                    // an answer saved there can reveal questions
    submits: target => !!target.closest('.ashby-application-form-submit-button'),
    confirmation: () => document.querySelector('.ashby-application-form-success-container'),
    refusal: () => {                             // without Ashby's list of things to try
      const box = document.querySelector('.ashby-application-form-failure-container, '
        + '.ashby-application-form-blocked-application-container');
      return box && (box.querySelector('[role="alert"]') || box);
    },
  };
})();

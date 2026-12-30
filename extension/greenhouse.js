/* What is particular to a Greenhouse form; form.js does the rest. */
const site = (() => {
  const tidy = text => text.replace(/\s+/g, ' ').trim();
  const sleep = ms => new Promise(done => setTimeout(done, ms));
  const find = field => document.querySelector(field.selector);
  const optionNodes = id => [...document.querySelectorAll(
    `[id^="${CSS.escape(`react-select-${id}-option-`)}"]`)].filter(n => n.checkVisibility());

  async function options(id, wait) {
    for (const end = Date.now() + wait; ;) {
      const nodes = optionNodes(id);
      if (nodes.length || Date.now() > end) return nodes;
      await sleep(50);
    }
  }

  function key(input, name) {                    // ArrowDown and Escape only
    input.dispatchEvent(new KeyboardEvent('keydown', { key: name, code: name, bubbles: true }));
  }

  function press(input) {
    const control = input.closest('.select__control');
    if (!control || input.getAttribute('aria-expanded') === 'true') return;
    for (const name of ['mousedown', 'mouseup', 'click']) {
      control.dispatchEvent(new MouseEvent(name, { bubbles: true, cancelable: true, button: 0 }));
    }
  }

  async function openMenu(field) {
    const input = find(field);
    press(input);
    const nodes = await options(field.id, 1500);
    if (nodes.length || input.getAttribute('aria-expanded') === 'true') return nodes;
    key(input, 'ArrowDown');
    return options(field.id, 1500);
  }

  function closeMenu(field) {
    const input = find(field);
    if (input.getAttribute('aria-expanded') !== 'true') return;
    key(input, 'Escape');
    input.blur();                                // the real form ignores the key
  }

  return {
    patience: 1000,                              // how long a page may take to show a form
    form: () => document.querySelector('form#application-form, form:has(#first_name)'),
    scan: form => scanForm(form),
    async complete(field) {                      // what only an open list tells
      if (field.kind !== 'select') return;
      field.multi = !!find(field).closest('.select__value-container--is-multi');
      if (field.id === 'candidate-location') return;       // looked up by typing
      field.options = (await openMenu(field)).map(n => ({ label: tidy(n.innerText) }));
      closeMenu(field);
    },
    async choose(field, labels) {
      for (const label of labels) {
        const option = (await openMenu(field)).find(n => tidy(n.innerText) === label);
        if (option) option.click();              // a list of several drops what is chosen
        await sleep(30);
      }
      closeMenu(field);
    },
    selected(field) {
      const box = find(field).closest('.select__value-container');
      return box ? [...box.querySelectorAll('.select__multi-value__label, .select__single-value')]
        .map(n => tidy(n.textContent)) : [];
    },
    // The first text put into the place list may open no list; clearing it first does.
    openPlaces(field, type) { press(find(field)); type(find(field), ''); },
    places: field => optionNodes(field.id),
    closePlaces: closeMenu,
    typed() {},
    async attached() {},
    holdsFile(field, name) {                     // the page may replace the input
      const input = find(field);
      const error = input && document.getElementById(`${field.id}-error`);
      if (error && error.textContent.trim()) return false;
      return !!(input && input.files.length && input.files[0].name === name)
        || [...document.querySelectorAll('[role="group"]')].some(g => g.textContent.includes(name));
    },
    async settle() {},
    submits: target => !!target.closest('button[type="submit"]'),
    confirmation: () => null,                    // told by the page that follows
    refusal: () => null,
  };
})();

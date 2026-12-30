/* In the employer's form shown inside the AutoApply page: lists the fields and puts in
   what AutoApply decided. It never submits, never presses Enter, never touches a human
   check, and reads back only the fields AutoApply names, never a one-time code. */
(() => {
  if (window.top === window) return;             // a form in its own tab is left alone
  const known = new Map();                       // field id -> what site.scan found
  const expected = new Map();                    // field id -> what the page must show
  let keep = [];
  let seen = false;
  let sent = 0;                                  // when the owner pressed Submit

  const sleep = ms => new Promise(done => setTimeout(done, ms));
  const tidy = text => text.replace(/\s+/g, ' ').trim();
  const address = () => location.href.split('#')[0];

  function tell(type, data) {
    try {
      chrome.runtime.sendMessage({ to: 'page', type, url: address(), ...data })
        .catch(e => console.debug('[helper] Not delivered:', e.message));
    } catch (e) {
      console.debug('[helper] The extension was updated:', e.message);
    }
  }

  const find = id => document.querySelector(known.get(id).selector);

  // -- text ---------------------------------------------------------------------

  /** Set a value the way typing does, so that the page's own scripts notice it. */
  function type(input, value, leave = true) {
    const kind = input.tagName === 'TEXTAREA' ? HTMLTextAreaElement : HTMLInputElement;
    Object.getOwnPropertyDescriptor(kind.prototype, 'value').set.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
    if (leave) site.typed(input);
  }

  // -- commands from the AutoApply page -------------------------------------------

  async function scan() {
    const fresh = site.scan(site.form()).filter(field => !known.has(field.id));
    for (const field of fresh) {
      known.set(field.id, field);
      await site.complete(field);
    }
    return { fields: fresh.map(field => ({
      ...field, selector: undefined, options: field.options.map(o => o.label) })) };
  }

  async function act(action, file) {
    const field = known.get(action.id);
    const input = action.do === 'boxes' ? null : find(action.id);
    if (action.do === 'text') {
      type(input, action.value);
      expected.set(action.id, action.value);
    } else if (action.do === 'tick') {
      if (!input.checked) input.click();
      expected.set(action.id, true);
    } else if (action.do === 'boxes') {
      for (const option of field.options) {
        const box = document.querySelector(option.selector);
        if (box.checked !== action.labels.includes(option.label)) box.click();
      }
      expected.set(action.id, action.labels);
    } else if (action.do === 'choose') {
      await site.choose(field, action.labels);
      expected.set(action.id, action.labels);
    } else if (action.do === 'resume') {
      const bytes = Uint8Array.from(atob(file.data), c => c.charCodeAt(0));
      const transfer = new DataTransfer();
      transfer.items.add(new File([bytes], file.name, { type: file.type }));
      input.files = transfer.files;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
      expected.set(action.id, file.name);
      await site.attached(field);
    }
  }

  async function fill({ actions, file }) {
    for (const action of actions) {
      if (!known.has(action.id)) continue;
      try {
        await act(action, file);
      } catch (e) {
        // One field must not stop the others; check() reports it.
        console.warn('[helper] A field could not be filled in:', action.id, e.name);
        expected.set(action.id, null);
      }
    }
    if (actions.length) await site.settle();
    return {};
  }

  /** The suggestions of the place list for this text. */
  async function look({ id, term }) {
    const field = known.get(id);
    const labels = () => site.places(field).map(n => tidy(n.innerText));
    const old = labels().join('\n');              // of the text before; may still be there
    for (let attempt = 0; attempt < 2; attempt++) {   // the first text may open no list
      site.openPlaces(field, type);
      type(find(id), term, false);
      for (const end = Date.now() + 3000; Date.now() < end;) {
        const now = labels();
        if (now.length && now.join('\n') !== old) return { labels: now };
        await sleep(50);
      }
    }
    return { labels: labels() };
  }

  async function pick({ id, label }) {
    const field = known.get(id);
    const option = label && site.places(field).find(n => tidy(n.innerText) === label);
    if (option) {
      option.click();
      expected.set(id, [label]);
    } else {
      site.closePlaces(field);
      type(find(id), '');
    }
    return {};
  }

  function shown(id) {
    const { kind, options: boxes } = known.get(id);
    if (kind === 'checkbox_group') {
      return boxes.filter(o => document.querySelector(o.selector).checked).map(o => o.label);
    }
    if (kind === 'select') return site.selected(known.get(id));
    const input = find(id);
    return kind === 'checkbox' ? input.checked : input.value.trim();
  }

  function holds(id, value) {
    if (value === null) return false;
    const { kind, type: inputType } = known.get(id);
    if (kind === 'file') return site.holdsFile(known.get(id), value);
    const now = shown(id);
    if (id === 'country') return now.length > 0;  // may show the flag and dial code only
    if (Array.isArray(value)) return [...now].sort().join('\n') === [...value].sort().join('\n');
    if (inputType === 'tel') {                   // the phone widget may reformat it
      const [a, b] = [value, now].map(v => v.replace(/\D/g, ''));
      return a === b || (b.length >= 7 && a.endsWith(b)) || (a.length >= 7 && b.endsWith(a));
    }
    return typeof value === 'boolean' ? now === value
      : now.replace(/\r\n/g, '\n') === value.replace(/\r\n/g, '\n').trim();
  }

  async function check() {
    await sleep(500);
    const wrong = [...expected].filter(([id, value]) => {
      try {
        return !holds(id, value);
      } catch (e) {
        console.debug('[helper] A field could not be read back:', id, e.name);
        return true;
      }
    }).map(([id]) => id);
    return { wrong, filled: expected.size - wrong.length };
  }

  const commands = { scan, fill, look, pick, check, watch: m => { keep = m.keep; return {}; } };

  chrome.runtime.onMessage.addListener(async message => {
    if (message.to !== 'form' || !Object.hasOwn(commands, message.type)) return;
    // The answers were made for this page. Another one must not get them.
    let answer = { error: 'other_page' };
    if (message.url === address() && site.form()) {
      try {
        answer = await commands[message.type](message);
      } catch (e) {
        console.warn('[helper] Could not', message.type, e.name);
        answer = { error: 'failed' };
      }
    }
    tell('reply', { ...answer, id: undefined, call: message.call });
  });

  // -- what the owner does ----------------------------------------------------------

  function sending() {
    sent = Date.now() + (site.refusal() ? 8000 : 0);   // an older refusal may still show
    const values = [];
    for (const id of keep) {
      try {
        const value = shown(id);
        if (value && value.length) {
          const one = known.get(id).kind === 'select' && !known.get(id).multi;
          values.push({ id, value: one ? value[0] : value });
        }
      } catch (e) {
        console.debug('[helper] An entry could not be read:', id, e.name);
      }
    }
    tell('sent', { values });
  }

  document.addEventListener('submit', event => {
    if (event.target === site.form()) sending();
  }, true);
  document.addEventListener('click', event => {
    if (event.isTrusted && event.target.closest && site.submits(event.target)) sending();
  }, true);

  async function start() {
    if (document.readyState !== 'complete') {
      await new Promise(done => window.addEventListener('load', done, { once: true }));
    }
    let last = null;
    let told = 0;
    for (let waited = 0; ; waited += 500) {
      const refusal = sent && Date.now() > sent && site.refusal();
      if (refusal) {                             // the form is still there to try again
        sent = 0;
        tell('refused', { text: refusal.innerText.trim().slice(0, 1000) });
      }
      if (site.form()) {
        if (!seen) {
          await sleep(1500);                     // the page's scripts take over first
          seen = true;
          tell('hello', {});
        }
      } else if ((seen || waited >= site.patience) && told < 8) {
        const confirmed = site.confirmation();
        const text = (confirmed || document.body).innerText.trim().slice(0, 5000);
        if (text && text !== last) {
          last = text;
          told += 1;
          tell('gone', { text, confirmed: !!confirmed });
        }
      }
      await sleep(500);
    }
  }
  start();
})();

/* The same function as _SCAN_JS in applyflow/preparers/greenhouse.py; a test keeps them equal. */
const scanForm = form => {
  const text = el => {
    if (!el) return '';
    const copy = el.cloneNode(true);
    copy.querySelectorAll('[aria-hidden="true"], .required').forEach(n => n.remove());
    return copy.textContent.replace(/\s+/g, ' ').trim().replace(/\s*\*$/, '');
  };
  const byId = id => id ? document.getElementById(id) : null;
  const sel = el => el.id ? `[id="${CSS.escape(el.id)}"]`
    : `[name="${CSS.escape(el.name)}"][value="${CSS.escape(el.value)}"]`;
  const labelFor = el => text(
    (el.id && form.querySelector(`label[for="${CSS.escape(el.id)}"]`)) || el.closest('label')
  ) || el.getAttribute('aria-label') || '';
  const out = [], groups = new Map();
  for (const el of form.querySelectorAll('input, textarea, select')) {
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'search'].includes(type)) continue;
    if (el.getAttribute('aria-hidden') === 'true' || el.disabled) continue;
    if (/captcha|turnstile/i.test(`${el.name} ${el.id}`)) continue;
    if (el.closest('.select__menu, .g-recaptcha, .h-captcha, .cf-turnstile')) continue;
    if (type !== 'file' && type !== 'checkbox' && !el.checkVisibility()) continue;
    const demographic = !!el.closest('[class*="eeoc"], [class*="demographic"]');
    let required = el.required || el.getAttribute('aria-required') === 'true';
    if (type === 'checkbox') {
      const set = el.closest('fieldset');
      if (set) {
        const id = set.id || el.name;
        let group = groups.get(set);
        if (!group) {
          const legend = set.querySelector('legend');
          group = {id, kind: 'checkbox_group', label: text(legend), demographic,
                   description: text(byId(`${id}-description`)), options: [],
                   required: set.getAttribute('aria-required') === 'true'
                     || !!(legend && /\*\s*$/.test(legend.textContent))};
          groups.set(set, group);
          out.push(group);
        }
        group.required = group.required || required;
        group.options.push({label: labelFor(el), selector: sel(el)});
        continue;
      }
    }
    const id = el.id || el.name;
    if (!id) continue;
    let kind = 'unsupported', label = labelFor(el);
    if (el.getAttribute('role') === 'combobox') kind = 'select';
    else if (el.tagName === 'TEXTAREA') kind = 'long_text';
    else if (type === 'checkbox') kind = 'checkbox';
    else if (type === 'file') {
      kind = 'file';
      const group = el.closest('[role="group"]');
      if (group) {
        label = text(byId(group.getAttribute('aria-labelledby'))) || label;
        required = required || group.getAttribute('aria-required') === 'true';
      }
    } else if (el.tagName === 'INPUT' && ['', 'text', 'email', 'tel', 'url'].includes(type)) {
      kind = 'text';
    }
    out.push({id, kind, label, required, demographic, type,
              selector: el.id ? `[id="${CSS.escape(el.id)}"]` : `[name="${CSS.escape(el.name)}"]`,
              description: text(byId(`${el.id}-description`)), options: []});
  }
  return out;
};
